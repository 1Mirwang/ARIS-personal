"""Display a saved credential on the local Windows desktop."""

import tkinter as tk
from tkinter import ttk

import routes


def show(profile: routes.Profile, active: dict | None) -> None:
    key = routes._secret(profile)
    fingerprint = routes.key_fingerprint(key)
    root = tk.Tk()
    root.title('SuperARIS · 已保存的 API Key')
    root.attributes('-topmost', True)
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=18)
    frame.pack(fill='both', expand=True)

    for label, value in (('配置', profile.label), ('Base URL', profile.endpoint),
                         ('认证变量', profile.auth_field), ('Key 指纹', fingerprint),
                         ('存放位置', str(routes.credential_location(profile)))):
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=(0, 5))
        ttk.Label(row, text=label, width=12).pack(side='left')
        ttk.Label(row, text=value, wraplength=510).pack(side='left')
    if active:
        loaded = active.get('credential', {}).get('fingerprint') if active.get('provider_route_confirmed') else None
        if loaded:
            status = f'会话启动指纹 {loaded}。'
            status += ' 与当前保存的 Key 一致。' if loaded == fingerprint else ' 与当前保存的 Key 不同。'
        else:
            status = '该会话启动时未记录 Key 指纹。此窗口显示当前保存的配置。'
        ttk.Label(frame, text=status, wraplength=520).pack(anchor='w', pady=(4, 8))

    value = tk.StringVar(value=key)
    entry = ttk.Entry(frame, width=76, textvariable=value, state='readonly', show='•')
    entry.pack(fill='x', pady=(6, 8))
    buttons = ttk.Frame(frame)
    buttons.pack(fill='x')
    visible = tk.BooleanVar(value=False)
    message = tk.StringVar()

    def copy():
        root.clipboard_clear()
        root.clipboard_append(value.get())
        root.update_idletasks()
        message.set('已复制到本机剪贴板。')

    ttk.Checkbutton(buttons, text='显示 Key', variable=visible,
                    command=lambda: entry.configure(show='' if visible.get() else '•')).pack(side='left')
    ttk.Button(buttons, text='复制 Key', command=copy).pack(side='left', padx=8)
    ttk.Label(buttons, textvariable=message).pack(side='left')
    ttk.Button(buttons, text='关闭', command=root.destroy).pack(side='right')
    root.bind('<Escape>', lambda _: root.destroy())
    root.mainloop()
