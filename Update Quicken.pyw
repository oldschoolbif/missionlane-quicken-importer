"""Windowed launcher. Double-click with Python for Windows installed."""
import sys
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

sys.path.insert(0, str(Path(__file__).resolve().parent / 'System'))
try:
    from quicken_statement_importer import main
    main()
except Exception as exc:
    root = tk.Tk(); root.withdraw()
    messagebox.showerror('Update Quicken', str(exc), parent=root)
    root.destroy()
