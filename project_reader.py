"""Limited, read-only ZIP project worker. Input is data, never a Python import path."""
import io, json, os, re, stat, sys, tokenize, zipfile, unicodedata
from pathlib import Path, PurePosixPath

if __name__=='__main__':
    # -I removes the application directory; restore only the trusted code directory.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    if sys.platform.startswith('linux'):
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(16,17))
        resource.setrlimit(resource.RLIMIT_AS,(384*1024**2,384*1024**2))
        resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))

import reader

class ProjectError(Exception):
    pass

MAX_ENTRIES=4000
MAX_UNPACKED=40*1024**2
MAX_SOURCE=8*1024**2
MAX_FILE=4*1024**2
SKIP=set('.git .hg .svn .venv venv virtualenv node_modules __pycache__ .pytest_cache .mypy_cache .ruff_cache .cache .tox .gradle .idea .next .nuxt .turbo .dart_tool .terraform .aws .ssh .gnupg .kube build dist coverage target vendor __macosx .eggs .yarn .pnpm-store'.split())
LOCKS=set('package-lock.json npm-shrinkwrap.json yarn.lock pnpm-lock.yaml poetry.lock uv.lock cargo.lock composer.lock pipfile.lock go.sum bun.lock'.split())
TEXT=set('py pyw pyi pyx ipynb txt md mdx rst adoc json jsonl jsonc yaml yml toml ini cfg conf config csv tsv xml html htm css scss sass less js cjs mjs jsx ts tsx mts cts vue svelte astro java kt kts scala gradle groovy dart swift m mm go mod rs rb php pl lua c cc h cxx hxx cpp hpp cs fs fsx csproj sln props targets vb sh zsh bash fish ps1 bat cmd dockerfile sql graphql gql proto prisma tf hcl nginx cmake r jl ex exs erl hs clj zig sol v log tex properties strings resx svg webmanifest vuex'.split())
NAMES=set('dockerfile makefile gnumakefile cmakelists.txt readme license changelog contributing gemfile procfile pipfile rakefile justfile vagrantfile jenkinsfile .gitignore .dockerignore .editorconfig .gitattributes .prettierrc .eslintrc .babelrc .env.example .env.sample .env.template .env.dist .eslintignore .npmignore'.split())
SECRET=set('id_rsa id_dsa id_ecdsa id_ed25519 credentials credentials.json service-account.json firebase-adminsdk.json .netrc .npmrc .pypirc .git-credentials .htpasswd .dockercfg .envrc secrets settings.local.json'.split())

def check(ok,msg):
    if not ok:
        raise ProjectError(msg)

def category(name):
    path=PurePosixPath(name.casefold())
    parts=path.parts
    n=parts[-1]
    if any(x in SKIP or x.endswith('.egg-info') for x in parts):
        return 'служебные каталоги'
    if any(x in SECRET or x.startswith('.env') and x not in NAMES or x.endswith(('.pem','.key','.pfx','.p12','.jks','.kdbx','.keystore')) or x.startswith(('secrets.','credentials.','service_account.','private_key.','passwords.')) or 'firebase-adminsdk' in x for x in parts):
        return 'возможные секреты'
    if n in LOCKS or n.endswith(('.map','.min.js','.min.css','.bundle.js')):
        return 'сгенерированные файлы и lock-файлы'
    if path.suffix in {'.docx','.pdf','.xlsx'}:
        return 'document'
    if n in NAMES or n.startswith(('dockerfile.','makefile.')) or path.suffix[1:] in TEXT:
        return 'source'
    return 'бинарные и другие форматы'

def decode_text(raw,name):
    if raw.startswith((bytes([255,254]),bytes([254,255]))):
        return raw.decode('utf-16')
    if bytes([0]) in raw:
        raise ValueError
    try:
        return raw.decode('utf-8-sig')
    except UnicodeError:
        return raw.decode('cp1251')

def load(raw):
    check(0<len(raw)<=8000000 and raw.startswith(b'PK'),'Нужен обычный ZIP до 8 МБ, без пароля.')
    files=[]
    omitted={}
    used=0
    def skip(reason):
        omitted[reason]=omitted.get(reason,0)+1
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries=z.infolist()
        check(len(entries)<=MAX_ENTRIES,'В ZIP более 4000 записей. Уберите зависимости, кэш и сборки.')
        check(sum(x.file_size for x in entries)<=MAX_UNPACKED,'После распаковки ZIP больше 40 МиБ. Уберите зависимости и сборки.')
        seen=set()
        for info in entries:
            name=unicodedata.normalize('NFC',info.filename.rstrip('/'))
            safe=bool(name) and len(name)<=360 and ':' not in name and chr(92) not in name and not any(unicodedata.category(c) in ('Cc','Cf') for c in name)
            check(safe and all(p not in ('','.','..') for p in name.split('/')),'В ZIP обнаружен небезопасный путь.')
            check(not (info.flag_bits&1) and not stat.S_ISLNK(info.external_attr>>16),'ZIP с паролями или символическими ссылками не поддерживается.')
            if info.is_dir():
                continue
            check(name not in seen,'В ZIP повторяются имена файлов. Устраните дубликаты.')
            seen.add(name)
            kind=category(name)
            if kind not in ('source','document'):
                skip(kind)
                continue
            check(info.file_size<=MAX_FILE,'Отдельный исходный файл больше 4 МиБ. Уберите сгенерированные данные или разделите этот файл.')
            check(info.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED),'Сохраните ZIP с обычным сжатием Deflate.')
            check(info.file_size<=max(1048576,info.compress_size*500),'Небезопасная степень сжатия ZIP. Уберите повторяющиеся данные.')
            with z.open(info) as fh:
                data=fh.read(MAX_FILE+1)
            check(len(data)==info.file_size,'ZIP повреждён или изменён.')
            try:
                if kind=='document':
                    text=reader.document(data,PurePosixPath(name).suffix.lower())
                else:
                    text=decode_text(data,name)
            except (MemoryError,RecursionError):
                raise
            except Exception:
                skip('непрочитанные документы или кодировки')
                continue
            if chr(0) in text:
                skip('бинарные и другие форматы')
                continue
            size=len(text.encode('utf-8'))
            used+=size
            check(used<=MAX_SOURCE,'Больше 8 МиБ извлечённого UTF-8 текста. Уберите крупные данные или разделите проект на модули.')
            files.append([name,text])
    check(files,'В ZIP нет читаемых исходников. Проверьте форматы, кодировку и исключённые каталоги.')
    return {'project':files,'skipped':omitted}

if __name__=='__main__':
    try:
        result=load(sys.stdin.buffer.read(8000001))
    except ProjectError as e:
        result={'error':str(e)}
    except Exception:
        result={'error':'Не удалось прочитать ZIP. Проверьте целостность архива и его размер.'}
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,separators=(',',':')).encode('utf-8'))
