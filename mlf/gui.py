"""Small portable front end; expensive reconstruction runs outside the GUI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from . import __version__
from . import update


def main(args=None):
    root=tk.Tk()
    root.title(f"Matchmove Lite Fast · {__version__}")
    root.geometry("760x570")
    root.minsize(680,490)
    app=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[1]
    packed=getattr(sys,"frozen",False)
    data=app/"data"
    settings=data/"settings.json"
    try: prefs=json.loads(settings.read_text())
    except (OSError,ValueError): prefs={}
    if args and len(args)==2 and args[0]=="--cleanup-stage":
        threading.Thread(target=update.cleanup,args=(app,args[1]),daemon=True).start()
    try: root.iconbitmap(str(Path(getattr(sys,"_MEIPASS",app))/"assets"/"logo.ico"))
    except tk.TclError: pass

    frame=ttk.Frame(root,padding=18)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="Matchmove Lite Fast",font=("Segoe UI",19,"bold")).pack(anchor="w")
    ttk.Label(frame,text="Camera solve & scene reconstruction · Sparse COLMAP preview").pack(anchor="w",pady=(0,14))
    plates=tk.StringVar(value=prefs.get("plates",""))
    output=tk.StringVar(value=prefs.get("output",""))
    guide=tk.StringVar(value=prefs.get("guide",""))
    mode=tk.StringVar(value=prefs.get("mode","Automatic"))
    stills=tk.BooleanVar(value=False)
    cpu=tk.BooleanVar(value=False)
    status=tk.StringVar(value="Ready")
    automatic=tk.BooleanVar(value=prefs.get("automatic_updates",False))

    def browse(var,kind="folder"):
        if kind=="folder": path=filedialog.askdirectory()
        elif kind=="output":
            parent=filedialog.askdirectory(title="Select parent folder for solve")
            path=str(Path(parent)/"matchmove_solve") if parent else ""
        else: path=filedialog.askopenfilename(filetypes=[("Camera JSON","*.json")])
        if path: var.set(path)
    for label,var,kind in [("Plate folder",plates,"folder"),("New output folder",output,"output"),("Guide camera JSON",guide,"file")]:
        row=ttk.Frame(frame);row.pack(fill="x",pady=4)
        ttk.Label(row,text=label,width=20).pack(side="left")
        ttk.Entry(row,textvariable=var).pack(side="left",fill="x",expand=True,padx=(0,6))
        ttk.Button(row,text="Browse…",command=lambda v=var,k=kind:browse(v,k)).pack(side="right")

    controls=ttk.Frame(frame);controls.pack(fill="x",pady=10)
    for label in ("Automatic","Guided"):
        ttk.Radiobutton(controls,text=label,variable=mode,value=label).pack(side="left",padx=(0,12))
    ttk.Checkbutton(controls,text="Unordered photos",variable=stills).pack(side="left",padx=(8,8))
    ttk.Checkbutton(controls,text="Force CPU",variable=cpu).pack(side="left")
    buttons=ttk.Frame(frame);buttons.pack(fill="x",pady=(0,8))
    log=tk.Text(frame,height=12,wrap="word",font=("Consolas",10),bg="#1c2227",fg="#d5e2e8",insertbackground="white")
    log.pack(fill="both",expand=True)
    ttk.Label(frame,textvariable=status).pack(anchor="w",pady=(10,0))
    process=None
    log_path=None
    position=0
    busy=False
    closed=False

    def save():
        try:
            data.mkdir(exist_ok=True)
            settings.write_text(json.dumps({"plates":plates.get(),"output":output.get(),"guide":guide.get(),"mode":mode.get(),"automatic_updates":automatic.get()},indent=2))
        except OSError: pass

    def close():
        nonlocal closed
        if process and process.poll() is None:
            messagebox.showinfo("Solve running","Wait for the solve to finish before closing.")
            return
        if busy:
            messagebox.showinfo("Updates","Wait until the update operation finishes.")
            return
        save(); closed=True;root.destroy()

    def poll():
        nonlocal position,process
        if log_path and log_path.exists():
            with log_path.open("r",encoding="utf-8",errors="replace") as f:
                f.seek(position); chunk=f.read();position=f.tell()
            if chunk: log.insert("end",chunk);log.see("end")
        code=process.poll()
        if code is None: root.after(250,poll);return
        status.set("Solve complete" if code==0 else "Partial solve — check output" if code==2 else f"Solve failed ({code})")
        start.configure(state="normal")
        try: log_path.unlink()
        except OSError: pass
        process=None

    def run():
        nonlocal process,log_path,position
        if busy or process is not None:return
        if not Path(plates.get()).is_dir() or not plates.get() or not output.get():
            messagebox.showerror("Input","Choose a plate folder and a new output folder.");return
        if Path(output.get()).exists():
            messagebox.showerror("Output","Output folder must not already exist.");return
        opts=[plates.get(),output.get()]
        if mode.get()=="Guided":
            if not Path(guide.get()).is_file():
                messagebox.showerror("Guide","Choose the reference camera JSON.");return
            opts+=["--guide",guide.get()]
        if stills.get():opts.append("--stills")
        if cpu.get():opts.append("--cpu")
        save()
        log.delete("1.0","end")
        try:
            data.mkdir(exist_ok=True)
            fd,name=tempfile.mkstemp(prefix="solve-",suffix=".log",dir=data)
            os.close(fd);log_path=Path(name);position=0
            cmd=[sys.executable] if packed else [sys.executable,"-m","mlf.launcher"]
            process=subprocess.Popen(cmd+["--worker",str(log_path),*opts],cwd=app)
        except OSError as e:
            messagebox.showerror("Solve",str(e));return
        status.set("Solving…")
        start.configure(state="disabled")
        root.after(250,poll)

    def update_check(manual=True):
        nonlocal busy
        if busy or process is not None:
            if manual:messagebox.showinfo("Updates","Wait until the current operation finishes.")
            return
        if not packed or os.name!="nt":
            if manual:messagebox.showinfo("Updates","Updates are available in the Windows portable package.")
            return
        busy=True;start.configure(state="disabled");status.set("Checking updates…")
        import queue
        q=queue.Queue()
        def task():
            try:q.put((update.check(__version__),None))
            except Exception as e:q.put((None,str(e)))
        threading.Thread(target=task,daemon=True).start()
        def got():
            nonlocal busy
            try:offer,error=q.get_nowait()
            except queue.Empty:root.after(150,got);return
            if error or not offer:
                busy=False;start.configure(state="normal");status.set("Ready")
                if manual:messagebox.showinfo("Updates",error or "You have the latest stable version.")
                return
            if not messagebox.askyesno("Update available",f"Version {offer['version']} is available.\n\n{offer['notes'][:1000]}\n\nDownload and restart?"):
                busy=False;start.configure(state="normal");status.set("Ready");return
            status.set("Downloading update…")
            def fetch():
                try:q.put((update.prepare(app,offer),None))
                except Exception as e:q.put((None,str(e)))
            threading.Thread(target=fetch,daemon=True).start()
            def downloaded():
                nonlocal busy
                try:stage,error=q.get_nowait()
                except queue.Empty:root.after(150,downloaded);return
                if not error:
                    try:update.launch_helper(app,stage,offer)
                    except Exception as e:error=str(e)
                busy=False
                if error:
                    start.configure(state="normal");status.set("Ready")
                    messagebox.showerror("Updates",error);return
                close()
            root.after(150,downloaded)
        root.after(150,got)

    start=ttk.Button(buttons,text="Solve",command=run)
    start.pack(side="left")
    ttk.Button(buttons,text="Check for updates…",command=update_check).pack(side="right")
    ttk.Checkbutton(buttons,text="Automatic update checks",variable=automatic,command=save).pack(side="right",padx=8)
    root.protocol("WM_DELETE_WINDOW",close)
    if automatic.get():root.after(2000,lambda:update_check(False))
    root.mainloop()
    return 0
