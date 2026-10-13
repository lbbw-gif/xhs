"""Exact original JavaScript strings from E04, verified offline.

Source: rea-xhs-e04/HANDOFF.json. No source scripts are executed on import.
"""

# backend.xhs.publish_note_action_v2.set_upload_page_style, co_consts[4]
# UTF-8 SHA256: d054d7c9d9458c9cfc7254ce151c38da2d507b3fd17cb2bad50b9b6d63bd354f
UPLOAD_PAGE_STYLE = '\n        var style = document.createElement(\'style\');\n        style.id = "__modal_temp__"\n        style.innerHTML = `\n            #creator-feedback-wrapper,\n            .cover-example-popover,\n            .chat-fab-wrap,\n            .chat-drawer-overlay,\n            .pk-cover-guide-popover,\n            .d-popover:has(.feature-guide),\n            .d-popover-tooltip{\n                display: none !important;\n            }\n        `;\n        document.head.appendChild(style);\n    '

# backend.xhs.publish_note_action_v2.set_modal_style, co_consts[4]
# UTF-8 SHA256: 01a14b2e7c32862a5042f9e48008f496b67fcb551fbb9c9812d62be06fa505a9
PRODUCT_MODAL_STYLE = '\n        var style = document.createElement(\'style\');\n        style.id = "product_modal"\n        style.innerHTML = `\n            .d-modal{\n                width: 100vw !important;\n                height: 100vh !important;\n                max-width: 100vw !important;\n                min-width: 100vw !important;\n                position: absolute;\n                top: 0px;\n                max-height: none;\n            }\n            /* 调整商品规格编辑图标的位置 */\n            .d-modal div:has(>.edit-icon){\n                overflow: hidden;\n                text-overflow: ellipsis;\n                width: 100px;\n                position: absolute;\n            }\n            .d-modal .edit-icon{\n                position: absolute;\n                z-index: 10000000;\n                left: 80px;\n            }\n        `;\n        document.head.appendChild(style);\n        '

# backend.xhs.manual_actions.ManualActions.show_cursor, co_consts[9]
# UTF-8 SHA256: 9a0e89c5553e7b2f767f09514354745e5733dda33234e6c188a3f795174b2d93
CURSOR_SCRIPT = "\n        // 创建一个圆点元素\n        const dot = document.createElement('div');\n        dot.id = '__pointer__';\n        dot.style.position = 'fixed';\n        dot.style.width = '10px';\n        dot.style.height = '10px';\n        dot.style.backgroundColor = 'red';\n        dot.style.borderRadius = '50%';\n        dot.style.pointerEvents = 'none'; // 防止圆点干扰鼠标事件\n        dot.style.zIndex = '1000000000'; // 确保圆点在最上层\n        document.body.appendChild(dot);\n\n        // 更新圆点的位置\n        document.addEventListener('mousemove', (event) => {\n            dot.style.left = `${event.clientX}px`;\n            dot.style.top = `${event.clientY}px`;\n        });\n        "
