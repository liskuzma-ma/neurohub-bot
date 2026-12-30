from pathlib import Path
if __name__ == '__main__':
    root = Path(__file__).resolve().parent
    target = root / 'Dockerfile'
    if not target.exists():
        (root / 'Dockerfile.txt').rename(target)
    if not (root / '.gitignore').exists():
        (root / '.gitignore').write_text('.env*\n.venv/\n__pycache__/\n*.pyc\n*.log\n*.dump\n',encoding='utf-8')
    if not (root / '.dockerignore').exists():
        (root / '.dockerignore').write_text('*\n!Dockerfile\n!requirements.txt\n!*.py\n',encoding='utf-8')
    print('Готово. Загрузите файлы в корень GitHub. Не загружайте секреты.')
