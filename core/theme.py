"""GradeDesk desktop tokens and optional Windows DPI setup."""
import sys
BG = '#F6F8FA'
PANEL = '#FFFFFF'
BORDER = '#E2E8F0'
BRAND = '#0E232B'
ACCENT = '#0D9488'
ACCENT_HOVER = '#0F766E'
SECONDARY_BORDER = '#CBD5E1'
SECONDARY_TEXT = '#1E293B'
SECONDARY_HOVER = '#F1F5F9'
TEXT = '#0F172A'
MUTED = '#475569'
GOLD = '#D99B4E'
GOLD_BG = '#FEF3C7'
GOLD_TEXT = '#854D0E'
ERROR = '#DC2626'
ERROR_HOVER = '#B91C1C'
ACCENT_LIGHT = '#E6F5F2'
NAV_ACTIVE = '#163F45'
NAV_HOVER = '#18333B'
NAV_TEXT = '#D8E6E9'
NAV_MUTED = '#9AB2B8'
DOT_IDLE = '#657D83'
CANVAS_BG = '#DCE3E8'
INK_RED = '#d90000'
INK_PENDING = '#dd8500'
SELECTION = '#007EAA'
READ_REGION = '#2474C8'

FAMILY = 'PingFang SC' if sys.platform == 'darwin' else 'Microsoft YaHei UI'
MONO = 'Menlo' if sys.platform == 'darwin' else 'Consolas'
BODY_PX = 14
TITLE_PX = 18
BUTTON_HEIGHT = 36
RADIUS = 8
SIDEBAR_WIDTH = 188
HEADER_HEIGHT = 52
SPACE = (4, 8, 12, 16, 24, 32)


def enable_windows_dpi():
    import sys
    if sys.platform!='win32':return False
    import ctypes
    try:
        result=ctypes.windll.shcore.SetProcessDpiAwareness(1)
        if result in (0,-2147024891):return True
    except (AttributeError,OSError):
        pass
    try:return bool(ctypes.windll.user32.SetProcessDPIAware())
    except (AttributeError,OSError):return False


def dpi_pixels(pixels,dpi=96):
    return max(1,round(pixels*max(96,dpi)/96))


def install_theme(root):
    from core.dialog_ui import install
    install(root)
    import tkinter.font as tkfont
    from tkinter import ttk
    style=ttk.Style(root)
    if 'clam' in style.theme_names():style.theme_use('clam')
    root.configure(background=BG)
    body_points=round(BODY_PX*72/96)
    for name in ('TkDefaultFont','TkTextFont','TkMenuFont','TkHeadingFont','TkCaptionFont','TkSmallCaptionFont','TkIconFont','TkTooltipFont'):
        if name in tkfont.names(root):
            tkfont.nametofont(name,root=root).configure(family=FAMILY,size=body_points)
    tkfont.nametofont('TkFixedFont',root=root).configure(family=MONO,size=10)
    root.option_add('*Toplevel.background',BG)
    root.option_add('*Listbox.background',PANEL)
    root.option_add('*Listbox.foreground',TEXT)
    root.option_add('*Text.background',PANEL)
    root.option_add('*Text.foreground',TEXT)
    root.option_add('*Text.font','TkTextFont')
    root.option_add('*Menu.background',PANEL)
    root.option_add('*Menu.foreground',TEXT)
    root.option_add('*Menu.activeBackground',ACCENT_LIGHT)
    root.option_add('*Menu.activeForeground',TEXT)
    style.configure('.',font='TkDefaultFont',background=BG,foreground=TEXT)
    style.configure('TNotebook',background=BG,borderwidth=0,tabmargins=(0,3,0,0))
    style.configure('TNotebook.Tab',padding=(14,7),background=BG,foreground=MUTED,bordercolor=BORDER,
                    lightcolor=BORDER,darkcolor=BORDER,focuscolor=BG)
    style.map('TNotebook.Tab',background=[('selected',PANEL),('active',SECONDARY_HOVER)],
              foreground=[('selected',ACCENT_HOVER)])
    style.layout('Workspace.TNotebook.Tab',[])
    style.configure('Workspace.TNotebook',tabmargins=0,borderwidth=0,background=BG)
    button=dict(width=0,padding=(12,7),background=PANEL,foreground=SECONDARY_TEXT,bordercolor=SECONDARY_BORDER,
                lightcolor=PANEL,darkcolor=PANEL,focuscolor=ACCENT)
    for name in ('TButton','Header.TButton','Compact.TButton','TMenubutton'):
        style.configure(name,**button)
        style.map(name,background=[('active',SECONDARY_HOVER),('disabled',BG)])
    style.configure('Compact.TButton',padding=(7,5))
    for name in ('Primary.TButton','Compact.Primary.TButton','Danger.TButton'):
        accent=ERROR if name=='Danger.TButton' else ACCENT
        style.configure(name,width=0,padding=(12,7) if name!='Compact.Primary.TButton' else (7,5),background=accent,
                        foreground=PANEL,bordercolor=accent,lightcolor=accent,darkcolor=accent,focuscolor=TEXT)
        style.map(name,background=[('disabled',SECONDARY_HOVER),('active',ERROR_HOVER if accent==ERROR else ACCENT_HOVER)],
                  foreground=[('disabled',MUTED),('!disabled',PANEL)])
    style.configure('Title.TLabel',font=(FAMILY,round(TITLE_PX*72/96),'bold'),foreground=TEXT)
    style.configure('Brand.TLabel',font=(FAMILY,13,'bold'),foreground=BRAND)
    style.configure('Muted.TLabel',foreground=MUTED)
    style.configure('Warning.TLabel',foreground=GOLD_TEXT)
    style.configure('Card.TFrame',background=PANEL,borderwidth=1,relief='solid',
                    bordercolor=BORDER,lightcolor=BORDER,darkcolor=BORDER)
    style.configure('Top.TFrame',background=PANEL)
    style.configure('CardTitle.TLabel',background=PANEL,foreground=TEXT,font=(FAMILY,11,'bold'))
    style.configure('Card.TLabel',background=PANEL,foreground=TEXT)
    style.configure('Mode.TLabel',background=PANEL,foreground=MUTED)
    style.configure('SkillWeak.TLabel',background=GOLD_BG,foreground=GOLD_TEXT,padding=(4,2))
    for prefix,color in (('Mode',PANEL),('SelectedMode',ACCENT_LIGHT)):
        style.configure(prefix+'.TFrame',background=color,relief='solid',borderwidth=1,
                        bordercolor=BORDER,lightcolor=BORDER,darkcolor=BORDER)
        style.configure(prefix+'.TRadiobutton',background=color,foreground=TEXT,font=(FAMILY,10,'bold'))
        style.configure(prefix+'.TLabel',background=color,foreground=MUTED)
    style.configure('TScrollbar',background=SECONDARY_BORDER,troughcolor=SECONDARY_HOVER,
                    bordercolor=SECONDARY_HOVER,lightcolor=SECONDARY_BORDER,darkcolor=SECONDARY_BORDER,arrowsize=10)
    style.map('TScrollbar',background=[('active',MUTED)])
    for name in ('TCombobox','TEntry'):
        style.configure(name,fieldbackground=PANEL,bordercolor=BORDER,lightcolor=PANEL,darkcolor=PANEL,
                        foreground=TEXT,selectbackground=ACCENT_LIGHT,selectforeground=TEXT)
        style.map(name,fieldbackground=[('readonly',PANEL),('disabled',SECONDARY_HOVER)])
    style.configure('Treeview',rowheight=dpi_pixels(30,root.winfo_fpixels('1i')),background=PANEL,
                    fieldbackground=PANEL,foreground=TEXT,bordercolor=BORDER,lightcolor=BORDER,darkcolor=BORDER)
    style.configure('Treeview.Heading',background=SECONDARY_HOVER,foreground=TEXT,padding=(7,5))
    style.map('Treeview',background=[('selected',ACCENT_LIGHT)],foreground=[('selected',TEXT)])
    style.configure('Horizontal.TProgressbar',background=ACCENT,troughcolor=ACCENT_LIGHT,
                    bordercolor=ACCENT_LIGHT,lightcolor=ACCENT,darkcolor=ACCENT,thickness=7)


def custom_widgets(root=None):
    import sys
    from contextlib import nullcontext, redirect_stderr
    from io import StringIO
    try:
        # The Windows GUI executable has no stderr, but the library can
        # write a font fallback warning during import.
        with redirect_stderr(StringIO()) if sys.stderr is None else nullcontext():
            import customtkinter
    except ImportError:
        return None
    customtkinter.deactivate_automatic_dpi_awareness()
    customtkinter.set_appearance_mode('light')
    if root is not None:customtkinter.set_widget_scaling(root.winfo_fpixels('1i')/96)
    return customtkinter


def rounded_card(parent, widgets=None):
    if widgets is not None:
        return widgets.CTkFrame(parent,fg_color=PANEL,corner_radius=RADIUS,border_width=1,border_color=BORDER)
    import tkinter as tk
    return tk.Frame(parent,bg=PANEL,highlightbackground=BORDER,highlightthickness=1,bd=0)
