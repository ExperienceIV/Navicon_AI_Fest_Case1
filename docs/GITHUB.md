# Загрузка на GitHub

Репозиторий подготовлен локально; публикация не выполнялась.

1. Создайте пустой репозиторий на GitHub без README, лицензии и .gitignore.
2. Из каталога проекта выполните (замените OWNER и REPOSITORY):

```bash
git remote add origin https://github.com/OWNER/REPOSITORY.git
git push -u origin main
```

Первоначальный коммит ещё не создан: в Git не настроены имя и email автора.
Укажите свои данные локально для этого проекта, затем создайте коммит:

```bash
git config user.name "Ваше имя"
git config user.email "Ваш email или GitHub noreply email"
git add .
git commit -m "Prepare Navicon desktop application"
git push -u origin main
```

`data/`, SQLite, логи, `.env`, кэши и локальные ярлыки исключены через `.gitignore`.
Файл `.env.example` содержит только пустые параметры. После клонирования база
создаётся автоматически; ярлыки создаются скриптом `scripts/install-shortcuts.sh`.
GitHub Actions запускает тесты на Python 3.11–3.14. Графическое окно в CI не проверяется.

Материалы кейса `Navicon-AI-Fest/` включены: исходный XLSX нужен для автоматического
импорта демонстрационных обращений. Открытая лицензия не назначалась: перед
публичной публикацией определите права на код и материалы организаторов.
