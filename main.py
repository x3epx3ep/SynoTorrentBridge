"""Запуск из исходников и из EXE. Аргументы обрабатывает syno_bridge.__main__,
версию приложения задаёт syno_bridge.__version__."""

from syno_bridge.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
