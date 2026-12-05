from __future__ import annotations

from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import traceback
import webbrowser

from superaris import state
from superaris.board import create_server
import routes


BG = '#edf2f6'
PAPER = '#ffffff'
INK = '#142437'
MUTED = '#526579'
BLUE = '#125b54'
GREEN = '#147450'
ERROR = '#a03529'
UI = 'Microsoft YaHei UI'
PREFS = routes.DATA / 'preferences.json'


class Panel:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title('SuperARIS · Orca 团队配置')
        self.root.geometry('1010x605')
        self.root.minsize(875, 540)
        self.root.configure(bg=BG)
        self.root.option_add('*Font', (UI, 10))
        self.styles()
        self.events = Queue()
        self.busy = False
        self.server = None
        self.cards = {}
        self.rows = {}
        self.task_values = {}
        self.test_states = {}
        try:
            self.prefs = state.read(PREFS, {})
        except (ValueError, OSError):
            self.prefs = {}
        self.project = tk.StringVar(value=self.prefs.get('project', str(routes.DEFAULT_PROJECT)))
        self.message = tk.StringVar(value='正在读取供应商…')
        self.heading = tk.StringVar(value='新团队')
        self.main_label = tk.StringVar(value='在 Orca 启动团队')
        self.build()
        self.refresh(initial=True)
        self.root.after(90, self.process_events)
        self.root.protocol('WM_DELETE_WINDOW', self.close)

    def styles(self):
        s = ttk.Style(self.root)
        s.theme_use('clam')
        s.configure('.', font=(UI, 10), foreground=INK)
        s.configure('TButton', padding=(12, 8), background=PAPER, bordercolor='#ced9e3')
        s.map('TButton', background=[('active', '#e4edf2'), ('disabled', '#edf1f4')])
        s.configure('Main.TButton', padding=(18, 10), background=BLUE, foreground='white', bordercolor=BLUE,
                    font=(UI, 10, 'bold'))
        s.map('Main.TButton', background=[('active', '#0f7469'), ('disabled', '#829794')],
              foreground=[('disabled', '#f0f3f2')])
        s.configure('TEntry', padding=(6, 6), fieldbackground=PAPER, foreground=INK, bordercolor='#ced9e3')
        s.configure('TCombobox', padding=(5, 6), fieldbackground=PAPER, foreground=INK,
                    bordercolor='#ced9e3', arrowsize=14, background='#f5f8fa')
        s.map('TCombobox', fieldbackground=[('readonly', PAPER), ('disabled', '#f0f3f6')],
              foreground=[('readonly', INK), ('disabled', MUTED)])

    def label(self, parent, text='', *, background=PAPER, color=INK, size=10, bold=False, **kwargs):
        return tk.Label(parent, text=text, bg=background, fg=color,
                        font=(UI, size, 'bold' if bold else 'normal'), anchor='w', **kwargs)

    def build(self):
        frame = tk.Frame(self.root, bg=BG, padx=28, pady=22)
        frame.pack(fill='both', expand=True)
        top = tk.Frame(frame, bg=BG)
        top.pack(fill='x')
        self.label(top, 'SuperARIS 角色配置', background=BG, size=23, bold=True).pack(side='left')
        self.label(top, 'Orca', background='#d9ebe7', color=BLUE, bold=True, padx=12, pady=5).pack(side='right')
        self.label(frame, '为每个角色指定供应商和模型，再启动一个 Orca 团队。', background=BG,
                   color=MUTED, size=11).pack(fill='x', pady=(4, 18))

        project_row = tk.Frame(frame, bg=PAPER, padx=15, pady=12, highlightthickness=1, highlightbackground='#d6e0e9')
        project_row.pack(fill='x')
        self.label(project_row, '研究项目文件夹', bold=True).pack(side='left', padx=(0, 14))
        self.project_entry = ttk.Entry(project_row, textvariable=self.project)
        self.project_entry.pack(side='left', fill='x', expand=True)
        self.project_entry.bind('<FocusOut>', self.update_project)
        self.project_entry.bind('<Return>', self.update_project)
        self.browse_button = ttk.Button(project_row, text='选择目录', command=self.browse)
        self.browse_button.pack(side='left', padx=(8, 0))
        self.label(frame, '存放研究资料、代码和团队进度。填入新路径时，启动会创建文件夹。',
                   background=BG, color=MUTED).pack(fill='x', pady=(5, 0))

        card = tk.Frame(frame, bg=PAPER, padx=16, pady=12, highlightthickness=1, highlightbackground='#d6e0e9')
        card.pack(fill='x', pady=(15, 0))
        card.columnconfigure(1, weight=5)
        card.columnconfigure(2, weight=3)
        for column, label in enumerate(('角色', '供应商 / 客户端', '模型 ID', '操作')):
            self.label(card, label, color=MUTED, bold=True).grid(row=0, column=column, sticky='w',
                                                                 padx=(0, 12), pady=(0, 6))
        for row, (role, label) in enumerate(routes.ROLES.items(), 1):
            role_label = self.label(card, label, bold=True, width=12)
            role_label.grid(row=row, column=0, sticky='w', pady=6)
            supplier = tk.StringVar()
            model = tk.StringVar()
            result = tk.StringVar(value='未测试')
            supplier_box = ttk.Combobox(card, textvariable=supplier, state='readonly', width=33)
            model_box = ttk.Combobox(card, textvariable=model, width=18)
            supplier_box.grid(row=row, column=1, padx=(0, 12), pady=6, sticky='ew')
            model_box.grid(row=row, column=2, padx=(0, 12), pady=6, sticky='ew')
            supplier_box.bind('<<ComboboxSelected>>', lambda _, r=role: self.select(r))
            model.trace_add('write', lambda *_, r=role: self.changed(r))
            action = tk.Frame(card, bg=PAPER)
            action.grid(row=row, column=3, sticky='w')
            test = ttk.Button(action, text='测试', width=7, command=lambda r=role: self.test(r))
            test.pack(side='left')
            badge = self.label(action, color=MUTED, textvariable=result, width=12)
            badge.pack(side='left', padx=(8, 0))
            self.rows[role] = {'supplier': supplier, 'model': model, 'result': result, 'supplier_box': supplier_box,
                               'model_box': model_box, 'test': test, 'badge': badge}

        links = tk.Frame(frame, bg=BG)
        links.pack(fill='x', pady=(15, 5))
        ttk.Button(links, text='配置共享 API', command=self.add_api).pack(side='left')
        ttk.Button(links, text='刷新卡片', command=self.refresh).pack(side='left', padx=8)
        self.label(links, '测试会发送一条短请求', background=BG, color=MUTED).pack(side='right')

        footer = tk.Frame(frame, bg=BG)
        footer.pack(side='bottom', fill='x')
        self.label(footer, background=BG, color=MUTED, textvariable=self.heading, bold=True).pack(anchor='w')
        self.status = self.label(footer, background=BG, color=MUTED, textvariable=self.message, wraplength=680, justify='left')
        self.status.pack(side='left', fill='x', expand=True, pady=(3, 0))
        self.go = ttk.Button(footer, textvariable=self.main_label, style='Main.TButton', command=self.launch)
        self.go.pack(side='right', padx=(10, 0))
        self.board = ttk.Button(footer, text='进度看板', command=self.open_board)
        self.board.pack(side='right')

    def project_path(self) -> Path:
        if not self.project.get().strip():
            raise ValueError('请选择工作区目录。')
        return Path(self.project.get().strip()).expanduser().resolve()

    def browse(self):
        folder = filedialog.askdirectory(parent=self.root, initialdir=routes.OUTPUTS, mustexist=False,
                                         title='选择或新建 SuperARIS 工作区')
        if folder:
            self.project.set(folder)
            self.update_project()

    def update_project(self, _=None):
        if self.busy:
            return
        try:
            bound = state.read(state.directory(self.project_path()) / 'launch.json', {})
        except (ValueError, OSError) as exc:
            self.show(str(exc), ERROR)
            return
        self.bound = bound
        self.heading.set('已有团队' if bound else '新团队')
        self.main_label.set('打开原 Orca 团队' if bound else '在 Orca 启动团队')
        self.board.configure(state='normal' if bound else 'disabled')
        for role, row in self.rows.items():
            recorded = bound.get('roles', {}).get(role)
            if bound and recorded:
                row['supplier'].set(recorded.get('provider') or f'{recorded["harness"]} · 客户端默认')
                row['model'].set(recorded.get('requested_model') or '客户端默认')
                row['result'].set('已绑定' if recorded.get('provider_route_confirmed') else '原会话')
            row['supplier_box'].configure(state='disabled' if bound else 'readonly')
            row['model_box'].configure(state='disabled' if bound else 'normal')
            if bound:
                row['test'].configure(text='复制提示', command=lambda r=role: self.copy_prompt(r),
                                      state='normal' if recorded and recorded.get('context', {}).get('prompt') else 'disabled')
            else:
                row['test'].configure(text='测试', command=lambda r=role: self.test(r), state='normal')
        if bound:
            self.show('该目录会恢复原角色和会话。需要改配时，请选择新的团队目录。')
        elif self.task_values:
            for role, row in self.rows.items():
                key, model = self.task_values[role]
                label = next((label for label, profile in self.cards.items() if profile.key == key), next(iter(self.cards)))
                row['supplier'].set(label)
                self.select(role, model)
            self.show('为角色选择订阅、AI Ping 或新中转。')

    def refresh(self, initial=False):
        if self.busy:
            return
        recorded = self.prefs.get('roles', {}) if initial else self.task_values
        try:
            profiles = routes.profiles()
        except Exception as exc:
            self.show(f'读取供应商失败（{type(exc).__name__}）。', ERROR)
            profiles = [routes.Profile(routes.OFFICIAL, 'codex', 'ChatGPT 官方订阅 · Codex', '官方订阅', ('gpt-5.6-luna',))]
        self.cards = {}
        for profile in profiles:
            label = profile.label if not profile.models or len([p for p in profiles if p.label == profile.label]) == 1 else (
                f'{profile.label} / {profile.models[0]}')
            if label in self.cards:
                label = f'{label} [{profile.id[-6:]}]'
            self.cards[label] = profile
        official = profiles[0]
        vals = tuple(self.cards)
        self.task_values = {role: tuple(recorded.get(role, (official.key, official.models[0]))) for role in routes.ROLES}
        for row in self.rows.values():
            row['supplier_box'].configure(values=vals)
        self.update_project()

    def select(self, role, preferred=None):
        row = self.rows[role]
        profile = self.cards.get(row['supplier'].get())
        if profile is None:
            return
        row['model_box'].configure(values=profile.models)
        row['model'].set(preferred if preferred is not None else next(iter(profile.models), ''))
        self.changed(role)

    def changed(self, role):
        row = self.rows.get(role)
        if not row:
            return
        profile = self.cards.get(row['supplier'].get())
        if profile:
            model = row['model'].get().strip()
            self.task_values[role] = (profile.key, model)
            tested = self.test_states.get((role, profile.key, profile.digest, model))
            label, color = tested or (('未测试', MUTED) if profile.ready else ('缺少 Key', ERROR))
            row['result'].set(label)
            row['badge'].configure(fg=color)

    def show(self, message, color=MUTED):
        self.message.set(message)
        self.status.configure(fg=color)

    def run(self, work, done, message):
        if self.busy:
            return
        self.busy = True
        self.go.configure(state='disabled')
        self.project_entry.configure(state='disabled')
        self.browse_button.configure(state='disabled')
        for row in self.rows.values():
            row['test'].configure(state='disabled')
            row['supplier_box'].configure(state='disabled')
            row['model_box'].configure(state='disabled')
        self.show(message)

        def job():
            try:
                self.events.put((done, work(), None))
            except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                self.events.put((done, None, str(exc)))
            except Exception:
                routes.DATA.mkdir(parents=True, exist_ok=True)
                (routes.DATA / 'panel-error.log').write_text(traceback.format_exc(), encoding='utf-8')
                self.events.put((done, None, '操作失败。详细错误已保存到本地 panel-error.log。'))

        Thread(target=job, daemon=True).start()

    def process_events(self):
        try:
            while True:
                done, result, error = self.events.get_nowait()
                if done is None:
                    self.show(result)
                    continue
                self.busy = False
                self.go.configure(state='normal')
                self.project_entry.configure(state='normal')
                self.browse_button.configure(state='normal')
                self.update_project()
                done(result, error)
        except Empty:
            pass
        self.root.after(90, self.process_events)

    def test(self, role):
        row = self.rows[role]
        profile = self.cards[row['supplier'].get()]
        model = row['model'].get().strip()

        def done(result, error):
            self.test_states[(role, profile.key, profile.digest, model)] = (
                ('失败', ERROR) if error else ('已回复', GREEN))
            self.changed(role)
            self.show(f'{routes.ROLES[role]} · {error or result}', ERROR if error else GREEN)

        self.run(lambda: routes.probe(profile, model), done, f'正在测试 {routes.ROLES[role]}…')

    def copy_prompt(self, role):
        record = self.bound.get('roles', {}).get(role, {})
        if record.get('provider') and not record.get('provider_route_confirmed'):
            self.show('该角色的供应商绑定未确认。请检查 Orca 的启动错误。', ERROR)
            return
        prompt = record.get('context', {}).get('prompt')
        if prompt:
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.show(f'已复制{routes.ROLES[role]}的工作包提示，可粘贴到对应的 Orca 窗格。', GREEN)

    def launch(self):
        if self.busy:
            return
        try:
            project = self.project_path()
            self.update_project()
            if self.bound:
                self.run(lambda: routes.resume(project), self.launch_done, '正在打开原 Orca 团队…')
                return
            selected = {role: (self.cards[row['supplier'].get()], row['model'].get().strip())
                        for role, row in self.rows.items()}
            for role, (profile, model) in selected.items():
                try:
                    routes.validate(profile, model)
                except ValueError as exc:
                    raise ValueError(f'{routes.ROLES[role]} · {exc}') from exc
            if not messagebox.askokcancel('启动团队', routes.view(project, selected), parent=self.root):
                return
            state.write(PREFS, {'project': str(project), 'roles': self.task_values})
            self.run(lambda: routes.start(project, selected, lambda msg: self.events.put((None, msg, None))),
                     self.launch_done, '正在通过 Orca 创建三个角色…')
        except (ValueError, OSError) as exc:
            self.show(str(exc), ERROR)

    def launch_done(self, result, error):
        self.show(error or result, ERROR if error else GREEN)

    def add_api(self):
        if self.busy:
            return
        window = tk.Toplevel(self.root)
        window.title('SuperARIS · 配置共享 API')
        window.configure(bg=PAPER, padx=20, pady=16)
        window.transient(self.root)
        window.grab_set()
        cards = {profile.label: profile for profile in routes.profiles() if profile.preset}
        fields = {name: tk.StringVar() for name in ('preset', 'endpoint', 'model', 'key')}
        fields['preset'].set(next(iter(cards)))
        native = tk.StringVar(value='Bearer Token')
        for index, (name, label) in enumerate((('preset', '供应商与协议'), ('endpoint', 'Base URL'),
                                              ('model', '模型 ID'), ('key', 'API Key'))):
            self.label(window, label).grid(row=index + 1, column=0, sticky='w', padx=(0, 10), pady=5)
            if name == 'preset':
                control = ttk.Combobox(window, textvariable=fields[name], values=tuple(cards), state='readonly', width=45)
                control.bind('<<ComboboxSelected>>', lambda _: load())
            else:
                control = ttk.Entry(window, textvariable=fields[name], width=48, show='•' if name == 'key' else '',
                                    state='readonly' if name == 'endpoint' else 'normal')
            control.grid(row=index + 1, column=1, sticky='ew', pady=5)
        auth_label = self.label(window, 'Claude 认证方式')
        auth_label.grid(row=6, column=0, sticky='w', pady=5)
        auth_box = ttk.Combobox(window, textvariable=native, values=('Bearer Token', 'x-api-key'), state='readonly')
        auth_box.grid(row=6, column=1, sticky='ew', pady=5)

        def load():
            profile = cards[fields['preset'].get()]
            fields['endpoint'].set(profile.endpoint)
            fields['model'].set(next(iter(profile.models), ''))
            fields['key'].set('')
            native.set('x-api-key' if profile.auth_field == 'ANTHROPIC_API_KEY' else 'Bearer Token')
            if profile.agent == 'claude':
                auth_label.grid()
                auth_box.grid()
            else:
                auth_label.grid_remove()
                auth_box.grid_remove()

        def save():
            try:
                profile = cards[fields['preset'].get()]
                routes.save_shared(profile.preset, fields['model'].get(), fields['key'].get(),
                                   'ANTHROPIC_API_KEY' if native.get() == 'x-api-key' else 'ANTHROPIC_AUTH_TOKEN')
            except (OSError, ValueError) as exc:
                messagebox.showerror('无法保存 API', str(exc), parent=window)
                return
            fields['key'].set('')
            window.destroy()
            self.refresh()
            self.show('API 配置已保存。', GREEN)

        ttk.Button(window, text='保存 API', style='Main.TButton', command=save).grid(row=7, column=1, sticky='e', pady=(10, 0))
        load()

    def open_board(self):
        try:
            project = self.project_path()
            if self.server:
                self.server.shutdown()
                self.server.server_close()
            self.server = create_server(project)
            Thread(target=self.server.serve_forever, daemon=True).start()
            webbrowser.open(f'http://127.0.0.1:{self.server.server_port}/?lang=zh')
        except (ValueError, OSError) as exc:
            self.show(str(exc), ERROR)

    def close(self):
        if self.busy:
            self.show('操作仍在进行，请等状态更新后再关闭。')
        else:
            self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    Panel(root)
    root.mainloop()
