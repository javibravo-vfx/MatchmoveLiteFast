"""Qt portable front end; costly reconstruction remains in a separate process."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading

from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSplitter, QToolButton, QVBoxLayout, QWidget)
from . import __version__, theme, update


class Window(QMainWindow):
    def __init__(self,args=()):
        super().__init__()
        self.setWindowTitle("Matchmove Lite Fast")
        self.setWindowIcon(theme.app_icon())
        self.resize(1050,670)
        self.setMinimumSize(680,450)
        self.setAcceptDrops(True)
        self.app_dir=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[1]
        self.packed=getattr(sys,"frozen",False)
        self.data=self.app_dir/"data"
        self.settings=self.data/"settings.json"
        try: self.prefs=json.loads(self.settings.read_text(encoding="utf-8"))
        except (OSError,ValueError): self.prefs={}
        if not isinstance(self.prefs,dict): self.prefs={}
        self.process=None
        self.log_path=None
        self.position=0
        self.busy=False
        self.jobs=queue.Queue()
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(150)
        self.build()
        if len(args)==2 and args[0]=="--cleanup-stage":
            threading.Thread(target=update.cleanup,args=(self.app_dir,args[1]),daemon=True).start()
        if self.auto.isChecked(): QTimer.singleShot(2500,lambda:self.check(False))

    def button(self,name,tip,action,checkable=False):
        b=QToolButton()
        b.setObjectName("ib")
        b.setIcon(theme.icon(name))
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.clicked.connect(action)
        return b

    def section(self,layout,title):
        f=QFrame();f.setObjectName("sec")
        v=QVBoxLayout(f);v.setContentsMargins(10,10,10,10);v.setSpacing(8)
        l=QLabel(title);l.setObjectName("title");v.addWidget(l)
        layout.addWidget(f)
        return v

    def path_field(self,layout,label,key,kind):
        l=QLabel(label);l.setObjectName("rowLabel");layout.addWidget(l)
        field=QLineEdit(str(self.prefs.get(key,"")))
        field.setPlaceholderText({"folder":"Choose plate folder","output":"Choose new solve folder","guide":"Choose camera JSON"}[kind])
        row=QHBoxLayout();row.addWidget(field,1)
        b=self.button("folder" if kind!="guide" else "files","Browse…",lambda:self.browse(field,kind))
        row.addWidget(b);layout.addLayout(row)
        return field

    def build(self):
        central=QWidget();central.setObjectName("root")
        outer=QVBoxLayout(central);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        self.setCentralWidget(central)
        bar=QFrame();bar.setObjectName("appbar")
        bh=QHBoxLayout(bar);bh.setContentsMargins(10,6,10,6);bh.setSpacing(6)
        self.open_btn=self.button("folder","Open plate folder (Ctrl+O)",lambda:self.browse(self.plates,"folder"))
        self.open_btn.setShortcut("Ctrl+O");bh.addWidget(self.open_btn)
        # Balance the three right-side icons so the caption is centered.
        bh.addSpacing(70)
        bh.addStretch(1)
        title=QLabel("Matchmove Lite Fast");title.setObjectName("title");bh.addWidget(title)
        bh.addStretch(1)
        self.gear=self.button("gear","Settings",self.show_menu);bh.addWidget(self.gear)
        self.panel_button=self.button("panel","Toggle side panel (Ctrl+Tab)",lambda checked:self.side.setVisible(checked),True)
        self.panel_button.setChecked(True);self.panel_button.setShortcut("Ctrl+Tab");bh.addWidget(self.panel_button)
        self.full=self.button("fullscreen","Fullscreen (F11)",lambda:self.showNormal() if self.isFullScreen() else self.showFullScreen())
        self.full.setShortcut("F11");bh.addWidget(self.full)
        outer.addWidget(bar)
        split=QSplitter(Qt.Orientation.Horizontal);outer.addWidget(split,1)
        left=QWidget();lv=QVBoxLayout(left);lv.setContentsMargins(12,12,12,12);lv.setSpacing(8)
        heading=QHBoxLayout();lbl=QLabel("Solve log");lbl.setObjectName("title");heading.addWidget(lbl)
        heading.addStretch(1);note=QLabel("COLMAP · Sparse reconstruction");note.setObjectName("note");heading.addWidget(note)
        lv.addLayout(heading)
        self.log=QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(10000)
        self.log.setPlaceholderText("Open a plate folder, choose a solve mode and press Solve.\nProgress and reconstruction statistics will appear here.")
        lv.addWidget(self.log,1)
        split.addWidget(left)
        self.side=QScrollArea();self.side.setObjectName("side");self.side.setWidgetResizable(True)
        self.side.setMinimumWidth(300)
        inner=QWidget();inner.setObjectName("sideInner");sv=QVBoxLayout(inner);sv.setContentsMargins(8,8,8,8);sv.setSpacing(6)
        sec=self.section(sv,"PLATES")
        self.plates=self.path_field(sec,"Plate folder","plates","folder")
        self.stills=QCheckBox("Unordered photos");sec.addWidget(self.stills)
        sec=self.section(sv,"CAMERA SOLVE")
        seg=QFrame();seg.setObjectName("seg");sh=QHBoxLayout(seg);sh.setContentsMargins(3,3,3,3);sh.setSpacing(2)
        self.mode=QButtonGroup(self)
        for i,label in enumerate(("Automatic","Guided")):
            b=QPushButton(label);b.setCheckable(True);self.mode.addButton(b,i);sh.addWidget(b,1)
            b.setChecked(label==self.prefs.get("mode","Automatic"))
        if self.mode.checkedId()<0:self.mode.button(0).setChecked(True)
        sec.addWidget(seg)
        self.guide=self.path_field(sec,"Reference camera JSON","guide","guide")
        self.guide_group=sec.itemAt(sec.count()-1).layout()
        self.guide_label=sec.itemAt(sec.count()-2).widget()
        self.mode.buttonToggled.connect(lambda *_:self.update_mode());self.update_mode()
        self.cpu=QCheckBox("Force CPU");sec.addWidget(self.cpu)
        sec=self.section(sv,"OUTPUT")
        self.output=self.path_field(sec,"New output folder","output","output")
        note=QLabel("Exports camera animation (JSON) and a sparse point cloud (PLY).");note.setObjectName("note");note.setWordWrap(True);sec.addWidget(note)
        self.start=QPushButton("Solve");self.start.setObjectName("primary");self.start.clicked.connect(self.run);sec.addWidget(self.start)
        sv.addStretch(1)
        self.side.setWidget(inner);split.addWidget(self.side);split.setStretchFactor(0,1);split.setStretchFactor(1,0);split.setSizes([710,330])
        bottom=QFrame();bottom.setObjectName("statusbar")
        b=QHBoxLayout(bottom);b.setContentsMargins(10,5,10,5)
        self.status=QLabel("Ready");self.status.setObjectName("status");b.addWidget(self.status,1)
        self.progress=QProgressBar();self.progress.setRange(0,0);self.progress.setFixedWidth(100);self.progress.hide();b.addWidget(self.progress)
        ver=QLabel("v"+__version__);ver.setObjectName("info");b.addWidget(ver);outer.addWidget(bottom)
        self.menu=QMenu(self)
        self.check_action=self.menu.addAction("Check for updates…",lambda:self.check(True))
        self.auto=QAction("Check for updates automatically",self,checkable=True)
        self.auto.setChecked(bool(self.prefs.get("automatic_updates",False)));self.auto.toggled.connect(self.save);self.menu.addAction(self.auto)

    def update_mode(self):
        enabled=self.mode.checkedId()==1
        self.guide_label.setEnabled(enabled)
        for i in range(self.guide_group.count()):self.guide_group.itemAt(i).widget().setEnabled(enabled)

    def show_menu(self):
        self.menu.popup(self.gear.mapToGlobal(QPoint(0,self.gear.height())))

    def browse(self,field,kind):
        if kind=="guide": path,_=QFileDialog.getOpenFileName(self,"Reference camera",field.text(),"Camera JSON (*.json)")
        elif kind=="output":
            parent=QFileDialog.getExistingDirectory(self,"Select parent folder for solve",field.text())
            path=str(Path(parent)/"matchmove_solve") if parent else ""
        else:path=QFileDialog.getExistingDirectory(self,"Open plate folder",field.text())
        if path:field.setText(path)

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() and any(Path(u.toLocalFile()).is_dir() for u in event.mimeData().urls()):event.acceptProposedAction()
    def dropEvent(self,event):
        for u in event.mimeData().urls():
            if Path(u.toLocalFile()).is_dir(): self.plates.setText(u.toLocalFile());event.acceptProposedAction();break

    def save(self,*_):
        try:
            self.data.mkdir(exist_ok=True)
            self.settings.write_text(json.dumps({"plates":self.plates.text(),"output":self.output.text(),"guide":self.guide.text(),"mode":self.mode.checkedButton().text(),"automatic_updates":self.auto.isChecked()},indent=2),encoding="utf-8")
        except OSError: pass

    def closeEvent(self,event):
        if self.process is not None or self.busy:
            QMessageBox.information(self,"Matchmove Lite Fast","Wait until the current operation finishes.")
            event.ignore();return
        self.save();event.accept()

    def working(self,active,text):
        self.start.setEnabled(not active)
        self.check_action.setEnabled(not active)
        self.status.setText(text)
        self.progress.setVisible(active)

    def run(self):
        if self.busy or self.process is not None:return
        plates=self.plates.text();output=self.output.text()
        if not plates or not Path(plates).is_dir() or not output:
            QMessageBox.warning(self,"Input","Choose a plate folder and a new output folder.");return
        if Path(output).exists():
            QMessageBox.warning(self,"Output","Output folder must not already exist.");return
        opts=[plates,output]
        if self.mode.checkedId()==1:
            if not Path(self.guide.text()).is_file():
                QMessageBox.warning(self,"Guide","Choose the reference camera JSON.");return
            opts+=["--guide",self.guide.text()]
        if self.stills.isChecked():opts.append("--stills")
        if self.cpu.isChecked():opts.append("--cpu")
        self.save();self.log.clear()
        try:
            self.data.mkdir(exist_ok=True)
            fd,name=tempfile.mkstemp(prefix="solve-",suffix=".log",dir=self.data)
            os.close(fd);self.log_path=Path(name);self.position=0
            cmd=[sys.executable] if self.packed else [sys.executable,"-m","mlf.launcher"]
            self.process=subprocess.Popen(cmd+["--worker",str(self.log_path),*opts],cwd=self.app_dir)
        except OSError as e:
            QMessageBox.warning(self,"Solve",str(e));return
        self.working(True,"Solving…")

    def poll_solve(self):
        code=self.process.poll()
        try:
            with self.log_path.open("r",encoding="utf-8",errors="replace") as f:
                f.seek(self.position);chunk=f.read();self.position=f.tell()
            if chunk:
                self.log.moveCursor(QTextCursor.MoveOperation.End);self.log.insertPlainText(chunk);self.log.ensureCursorVisible()
        except OSError: pass
        if code is None:return
        self.working(False,"Solve complete" if code==0 else "Partial solve — check output" if code==2 else f"Solve failed ({code})")
        try:self.log_path.unlink()
        except OSError:pass
        self.process=None

    def check(self,manual=True):
        if self.busy or self.process is not None:return
        if not self.packed or os.name!="nt":
            if manual:QMessageBox.information(self,"Updates","Updates are available in the Windows portable package.")
            return
        self.busy=True;self.working(True,"Checking updates…")
        self.background("check",lambda:update.check(__version__),manual)

    def background(self,kind,fn,ctx):
        def job():
            try:self.jobs.put((kind,fn(),None,ctx))
            except Exception as e:self.jobs.put((kind,None,str(e),ctx))
        threading.Thread(target=job,daemon=True).start()

    def tick(self):
        if self.process is not None:self.poll_solve()
        try:kind,result,error,ctx=self.jobs.get_nowait()
        except queue.Empty:return
        if kind=="check":
            if error or not result:
                self.busy=False;self.working(False,"Ready")
                if ctx:QMessageBox.information(self,"Updates",error or "You have the latest stable version.")
                return
            if QMessageBox.question(self,"Update available",f"Version {result['version']} is available.\n\n{result['notes'][:1000]}\n\nDownload and restart?")!=QMessageBox.StandardButton.Yes:
                self.busy=False;self.working(False,"Ready");return
            self.working(True,"Downloading update…")
            self.background("download",lambda:update.prepare(self.app_dir,result),result)
        else:
            if not error:
                try:update.launch_helper(self.app_dir,result,ctx)
                except Exception as e:error=str(e)
            self.busy=False
            if error:
                self.working(False,"Ready");QMessageBox.warning(self,"Updates",error);return
            self.close()


def create_window(args=()):
    app=QApplication.instance() or QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    app.setStyleSheet(theme.stylesheet(theme.load_fonts()))
    app.setWindowIcon(theme.app_icon())
    window=Window(args)
    return app,window


def main(args=None):
    app,window=create_window(args or ())
    window.show();theme.dark_titlebar(window)
    return app.exec()
