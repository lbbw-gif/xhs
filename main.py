if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    from xhs_assistant.app import main
    raise SystemExit(main())
