import io, re, json, ast, zipfile, tokenize, unicodedata, textwrap
from pathlib import Path
from importlib.util import find_spec

FORMATS = ('zip','py','docx','pdf','xlsx','txt')
ALIASES = {'word':'docx','ворд':'docx','ворде':'docx','ворда':'docx','excel':'xlsx','эксель':'xlsx','экселе':'xlsx','пдф':'pdf','зип':'zip'}
BRAND = re.compile(r'(?i)plus[ ._-]*vibe(?:[ ._-]*api)?(?:[.]ru)?|плюс[ ._-]*вайб(?:[ ._-]*апи)?')

def public(s):
    s = unicodedata.normalize('NFC',s)
    s = ''.join(c for c in s if c not in (chr(8203),chr(8204),chr(8205),chr(65279)))
    return BRAND.sub('NeuroHub',s)

def infer(s):
    t = s.casefold()
    if not re.search(r'создай|создать|сделай|сформируй|отправь|пришли|выгрузи|сохрани|верни|оформи|подготовь|собери|упакуй|дай файл|напиши|экспортируй|скачать|generate|export|create',t):
        return None
    if re.search(r'не (?:создавай|делай|отправляй|нужен файл)|без файла',t):
        return None
    names = '|'.join((*FORMATS,*ALIASES))
    rx = r'(?<![а-яa-z0-9_])('+names+r')(?![а-яa-z0-9_])'
    explicit = re.findall(r'(?:в |как |формате |файлом |виде |сохрани в )[.]?'+rx,t)
    found = explicit or re.findall(rx,t)
    if not found:
        return None
    return ALIASES.get(found[-1],found[-1])

RULES = {
    'zip':'Верни только JSON объект с полем files: массив объектов path и content. Каждый content — полный UTF-8 текст файла, без base64. До 24 файлов. Относительные пути с /, без точек перехода. Только исходные тексты, никакого бинарного содержимого. Не используй многоточие вместо кода.',
    'xlsx':'Верни только JSON объект с полем sheets: массив объектов name и rows. rows — массив массивов из строк, чисел, логических значений или null. Первая строка — заголовки. До 8 листов. Значения, не формулы.',
    'py':'Верни только полный синтаксически корректный Python 3.12 код. Без внешних пояснений и Markdown.',
    'txt':'Верни только готовое содержимое текстового файла без внешнего оформления.',
    'docx':'Верни только текст документа. Заголовки обозначь # и ##. Абзац на строку. Без предисловия и без ссылок на скачивание.',
    'pdf':'Верни только текст документа. Заголовки обозначь # и ##. Абзац на строку. Без таблиц Markdown, эмодзи и ссылок на скачивание.'}

def clean_fence(s):
    lines = s.strip().splitlines()
    if len(lines)>1 and lines[0].startswith('```') and lines[-1].strip()=='```':
        return '\n'.join(lines[1:-1])
    return s.strip()

def safe_path(name):
    if not isinstance(name,str) or not 0<len(name)<=180 or chr(92) in name or ':' in name or any(ord(c)<32 for c in name):
        raise ValueError('path')
    parts = name.split('/')
    if len(parts)>12 or any(not p or p in ('.','..') or p.endswith(('.', ' ')) for p in parts):
        raise ValueError('path')
    return name

def table(data,out):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill
    from openpyxl.utils import get_column_letter
    sheets = json.loads(data)['sheets']
    if not isinstance(sheets,list) or not 1<=len(sheets)<=8:
        raise ValueError
    book = Workbook()
    book.remove(book.active)
    for page in sheets:
        name = re.sub(r'[^а-яА-ЯёЁa-zA-Z0-9 _-]','_',str(page.get('name','Лист')))[:28] or 'Лист'
        ws = book.create_sheet(name)
        rows = page['rows']
        if not isinstance(rows,list) or not 1<=len(rows)<=2000:
            raise ValueError
        width = {}
        for i,row in enumerate(rows,1):
            if not isinstance(row,list) or not 1<=len(row)<=64:
                raise ValueError
            for j,value in enumerate(row,1):
                if value is not None and type(value) not in (str,float,int,bool):
                    raise ValueError
                if len(str(value))>32000:
                    raise ValueError
                c = ws.cell(i,j,value)
                if isinstance(value,str):
                    c.data_type='s'
                width[j] = min(54,max(width.get(j,12),len(str(value))+3))
                if i==1:
                    c.font = Font(color='FFFFFF',bold=True)
                    c.fill = PatternFill('solid',fgColor='17537A')
        for j,w in width.items():
            ws.column_dimensions[get_column_letter(j)].width=w
        ws.freeze_panes='A2'
        ws.auto_filter.ref=ws.dimensions
    book.save(out)

def pdf(data,out):
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.pagesizes import A4
    path = Path(next(iter(find_spec('font_roboto').submodule_search_locations))) / 'files' / 'Roboto-Regular.ttf'
    pdfmetrics.registerFont(TTFont('Body',str(path)))
    doc = canvas.Canvas(out,pagesize=A4)
    doc.setTitle('NeuroHub')
    y = 790
    for line in data.splitlines():
        heading = line.startswith(('# ','## '))
        size = 15 if heading else 11
        line = line.lstrip('# ').expandtabs(4) if heading else line.expandtabs(4)
        current = ''
        for word in re.findall(r'[^ ]+ *| +',line)+['']:
            if current and (not word or pdfmetrics.stringWidth(current+word,'Body',size)>492):
                if y<55:
                    doc.showPage()
                    y=790
                doc.setFillColorRGB(*((0.08,0.28,0.45) if heading else (0.12,0.15,0.18)))
                doc.setFont('Body',size)
                doc.drawString(49,y,current.rstrip())
                y-=size+5
                current=''
            for chunk in textwrap.wrap(word,width=48,replace_whitespace=False,drop_whitespace=False,break_on_hyphens=False) or [word]:
                if pdfmetrics.stringWidth(current+chunk,'Body',size)<=492:
                    current+=chunk
                else:
                    for char in chunk:
                        if pdfmetrics.stringWidth(current+char,'Body',size)>492:
                            if y<55:
                                doc.showPage()
                                y=790
                            doc.setFont('Body',size)
                            doc.drawString(49,y,current)
                            y-=size+5
                            current=''
                        current+=char
        y-=6 if line else 12
    doc.save()

def render(fmt,body):
    if fmt not in FORMATS or not body.strip() or len(body)>150000:
        raise ValueError
    data = public(clean_fence(body))
    out = io.BytesIO()
    if fmt=='py':
        ast.parse(data)
        return (data+'\n').encode()
    if fmt=='txt':
        return data.encode()
    if fmt=='docx':
        from docx import Document
        doc=Document()
        for line in data.splitlines():
            if line.startswith(('# ','## ')):
                doc.add_heading(line.lstrip('# '),level=1 if line.startswith('# ') else 2)
            else:
                doc.add_paragraph(line)
        doc.save(out)
    elif fmt=='pdf':
        pdf(data,out)
    elif fmt=='xlsx':
        table(public_json(data),out)
    elif fmt=='zip':
        files = json.loads(public_json(data))['files']
        if not isinstance(files,list) or not 1<=len(files)<=24:
            raise ValueError
        seen = set()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
            for f in files:
                path = safe_path(f['path'])
                suffix = Path(path).suffix.lower()
                if suffix not in ('.py','.txt','.md','.csv','.json','.yaml','.yml','.toml','.html','.css','.js','.ts','.sql','.ini','.xml','.cfg','.gitignore','.example','') or path.casefold() in seen:
                    raise ValueError
                seen.add(path.casefold())
                if not isinstance(f['content'],str):
                    raise ValueError
                if suffix=='.py':
                    ast.parse(f['content'])
                z.writestr(path,f['content'].encode())
    return out.getvalue()

def public_json(s):
    return public(json.dumps(json.loads(s),ensure_ascii=False,allow_nan=False))
