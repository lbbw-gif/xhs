if __name__ == '__main__':
    from multiprocessing import freeze_support
    freeze_support()
    from xhs_assistant import manual_notes
    manual_notes.ENABLED = True
    import sys
    if len(sys.argv) > 1 and sys.argv[1].startswith('chrome-extension://'):
        from xhs_assistant.qianfan_edge import host
        raise SystemExit(host())
    from xhs_assistant.app import main
    raise SystemExit(main())
