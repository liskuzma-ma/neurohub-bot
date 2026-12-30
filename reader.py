import base64, io, json, os, sys, stat, zipfile, re, tokenize
from pathlib import Path
from defusedxml.ElementTree import fromstring
from PIL import Image, ImageOps

TEXT = {'.py','.txt','.md','.csv','.json','.toml','.yml','.yaml','.xml','.css','.html','.js','.ts','.sql','.cfg','.ini'}
DOCS = {'.docx','.xlsx','.pdf'}
PICS = {'.jpg','.jpeg','.png','.webp'}
LIMIT=60000

class Invalid(Exception):
    pass

def check(ok,reason='Файл имеет неподдерживаемую структуру или превышает лимит.'): 
    if not ok:
        raise Invalid(reason)

def bounded(parts):
    size=0
    result=[]
    for s in parts:
        size+=len(s)+1
        check(size<=LIMIT,'Слишком много текста. Пришлите меньший фрагмент, до 60 000 символов.')
        result.append(s)
    return '\n'.join(result)

def archive(raw,office=False):
    check(raw.startswith(b'PK'))
    z=zipfile.ZipFile(io.BytesIO(raw))
    entries=z.infolist()
    check(len(entries)<=(500 if office else 100),'Слишком много элементов в архиве.')
    total=0
    seen=set()
    for m in entries:
        name=m.filename.rstrip('/')
        check(0<len(name)<=240 and ':' not in name and chr(92) not in name and not any(ord(c)<32 for c in name))
        check(not any(p in ('','.','..') for p in name.split('/')) and name.casefold() not in seen)
        seen.add(name.casefold())
        check(not stat.S_ISLNK(m.external_attr>>16) and not (m.flag_bits & 1),'Ссылки и зашифрованные архивы не поддерживаются.')
        check(m.compress_type in (0,8) and m.file_size<=12000000 and m.file_size<=max(65536,m.compress_size*200))
        total+=m.file_size
        check(total<=20000000,'Архив слишком большой после распаковки.')
    return z

def plain(raw,ext):
    check(len(raw)<=350000,'Текстовый файл слишком велик.')
    if raw.startswith((bytes([255,254]),bytes([254,255]))):
        return raw.decode('utf-16')
    check(bytes([0]) not in raw)
    if ext=='.py':
        enc,_=tokenize.detect_encoding(io.BytesIO(raw).readline)
        check(enc.lower() in ('utf-8','utf-8-sig','cp1251','windows-1251','ascii'))
        return raw.decode(enc)
    try:
        return raw.decode('utf-8-sig')
    except UnicodeError:
        return raw.decode('cp1251')

def word(raw):
    with archive(raw,True) as z:
        xml=fromstring(z.read('word/document.xml'))
        return bounded(''.join(t.text or '' for t in p.iterfind('.//{*}t')) for p in xml.iterfind('.//{*}p'))

def excel(raw):
    with archive(raw,True) as z:
        shared=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            root=fromstring(z.read('xl/sharedStrings.xml'))
            shared=[''.join(e.text or '' for e in x.iterfind('.//{*}t')) for x in root.findall('{*}si')]
        workbook=fromstring(z.read('xl/workbook.xml'))
        rels=fromstring(z.read('xl/_rels/workbook.xml.rels'))
        paths={r.get('Id'):r.get('Target','') for r in rels if r.get('TargetMode')!='External'}
        def cells():
            for sheet in workbook.iterfind('.//{*}sheet'):
                key=next((v for k,v in sheet.attrib.items() if k.endswith('}id')),None)
                target=paths.get(key,'')
                target=target.lstrip('/') if target.startswith('/') else 'xl/'+target
                if not target.startswith('xl/worksheets/'):
                    continue
                yield 'Лист: '+sheet.get('name','')
                root=fromstring(z.read(target))
                for c in root.iterfind('.//{*}sheetData/{*}row/{*}c'):
                    v=c.findtext('{*}v','')
                    if c.get('t')=='s':
                        v=shared[int(v)]
                    elif c.get('t')=='inlineStr':
                        v=''.join(t.text or '' for t in c.iterfind('.//{*}t'))
                    formula=c.findtext('{*}f')
                    if formula:
                        v='='+formula+'; сохранено: '+v
                    if v:
                        yield c.get('r','')+': '+v
        return bounded(cells())

def document(raw,ext):
    if ext in TEXT:
        return plain(raw,ext)
    if ext=='.docx':
        return word(raw)
    if ext=='.xlsx':
        return excel(raw)
    if ext=='.pdf':
        from pypdf import PdfReader
        check(raw.startswith(b'%PDF-'))
        pdf=PdfReader(io.BytesIO(raw))
        check(not pdf.is_encrypted and len(pdf.pages)<=60,'Нужен PDF без пароля до 60 страниц.')
        def pages():
            found=False
            for i,page in enumerate(pdf.pages,1):
                s=(page.extract_text() or '').strip()
                found=found or bool(s)
                yield 'Страница '+str(i)+': '+(s or '[нет текстового слоя]')
            check(found,'PDF без текста. Для анализа сканов пришлите страницы как фотографии.')
        return bounded(pages())
    raise Invalid('Пришлите TXT, PY, PDF, DOCX, XLSX, ZIP или фото JPEG, PNG, WebP.')

def project(raw):
    with archive(raw) as z:
        def parts():
            found=False
            for info in z.infolist():
                if info.is_dir():
                    continue
                name=info.filename
                low=name.lower()
                p=Path(low)
                if any(x.startswith('.') or x in ('node_modules','venv','__pycache__') for x in p.parts) or any(x in low for x in ('secrets','credentials','id_rsa','password')):
                    yield '[служебный файл пропущен]'
                    continue
                ext=p.suffix
                if p.name in ('dockerfile','makefile','readme','license'):
                    ext='.txt'
                if ext not in TEXT|DOCS:
                    yield '[пропущен: '+name+']'
                    continue
                found=True
                yield '--- '+name+' ---'
                yield document(z.read(info),ext)
            check(found,'В ZIP не найдено поддерживаемых документов или исходников.')
        return bounded(parts())

def photo(raw,edit):
    Image.MAX_IMAGE_PIXELS=20000000
    with Image.open(io.BytesIO(raw),formats=['JPEG','PNG','WEBP']) as src:
        check(src.width*src.height<=20000000 and not getattr(src,'is_animated',False),'Требуется статичное изображение до 20 Мп.')
        limit = 2048 if edit else 1600
        src.draft('RGB',(limit,limit))
        img=ImageOps.exif_transpose(src)
        img.thumbnail((limit,limit))
        alpha=edit and ('A' in img.getbands() or 'transparency' in img.info)
        out=io.BytesIO()
        if alpha:
            img.convert('RGBA').save(out,'PNG')
            kind='png'
        else:
            img.convert('RGB').save(out,'JPEG',quality=89)
            kind='jpeg'
        check(out.tell()<6000000,'Слишком большой файл после подготовки. Уменьшите изображение.')
        return 'data:image/'+kind+';base64,'+base64.b64encode(out.getvalue()).decode('ascii')

def read(raw,ext,edit=False):
    check(len(raw)<=8000000,'Лимит одного файла — 8 МБ.')
    if ext in PICS:
        return {'image':photo(raw,edit)}
    check(ext in DOCS|{'.zip','.py','.txt'},'Поддерживаются файлы ZIP, PY, DOCX, PDF, XLSX, TXT и изображения JPG, PNG, WebP.')
    data=project(raw) if ext=='.zip' else document(raw,ext)
    check(data.strip(),'В документе не найден текст.')
    check(len(data)<=LIMIT,'Лимит — 60 000 символов. Разделите документ.')
    return {'text':data.replace(chr(0),'')}

if __name__=='__main__':
    if sys.platform.startswith('linux'):
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(10,11))
        resource.setrlimit(resource.RLIMIT_AS,(384*1024**2,384*1024**2))
        resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))
    try:
        result=read(sys.stdin.buffer.read(8000001),sys.argv[1],sys.argv[2]=='1')
    except Invalid as e:
        result={'error':str(e)}
    except Exception:
        result={'error':'Не удалось прочитать файл. Проверьте формат, размер и отсутствие пароля.'}
    print(json.dumps(result))
