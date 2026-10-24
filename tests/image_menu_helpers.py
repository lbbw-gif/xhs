def menu_action(helper, action, row=None):
    menu=helper.build_menu(helper.gallery.currentRow() if row is None else row)
    assert menu is not None
    helper._test_menu=menu  # Keep the native menu alive until its action is triggered.
    return next(item for item in menu.actions() if item.data()==action)
