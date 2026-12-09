"""Qt portable front end; costly reconstruction remains in a separate process."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtGui import QAction, QTextCursor, QPixmap, QPainter, QColor
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSlider, QSplitter, QToolButton, QVBoxLayout, QWidget)
from . import __version__, theme, update, engines
from .progress import Reader, STAGES


class PlatePreview(QWidget):
    def __init__(self):
        super().__init__()
        self.pix=QPixmap()
        self.setMinimumHeight(130)
    def set_preview(self,data):
        self.pix.loadFromData(data,"PNG");self.update()
    def set_file(self,path):
        self.pix=QPixmap(str(path));self.update()
    def clear(self):
        self.pix=QPixmap();self.update()
    def paintEvent(self,event):
        p=QPainter(self);p.fillRect(self.rect(),QColor("#181818"))
        if self.pix.isNull():
            p.setPen(QColor("#8f8f8f"));p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,"Drop EXR frames or a folder here")
        else:
            pix=self.pix.scaled(self.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((self.width()-pix.width())//2,(self.height()-pix.height())//2,pix)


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
        self.selection=None
        self.selection_path=None
        self.monitor_stop=None
        self.monitor_done=None
        self.finish_deadline=None
        self.monitor_queue=queue.Queue()
        self.drop_queue=queue.Queue();self.drop_token=0
        self.started=0
        self.cancelled=False
        self.phase="Ready"
        self.busy=False
        self.review_files=[];self.review_errors={};self.review_dir=None
        self.jobs=queue.Queue()
        self.download_updates=queue.Queue()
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
        self.open_files_btn=self.button("files","Open image files",self.open_files)
        bh.addWidget(self.open_files_btn)
        bh.addSpacing(35)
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
        heading=QHBoxLayout();lbl=QLabel("Solve progress");lbl.setObjectName("title");heading.addWidget(lbl)
        heading.addStretch(1);note=QLabel("COLMAP · Sparse reconstruction");note.setObjectName("note");heading.addWidget(note)
        lv.addLayout(heading)
        self.phase_label=QLabel("Ready");self.phase_label.setStyleSheet("font-size: 13pt; color: #e0e0e0; font-weight: 600;")
        lv.addWidget(self.phase_label)
        self.steps=QLabel("Prepare  ›  Features  ›  Match  ›  Solve  ›  Export")
        self.steps.setObjectName("note");lv.addWidget(self.steps)
        self.detail=QLabel("Select overlapping plates to start.");self.detail.setWordWrap(True);lv.addWidget(self.detail)
        self.stage_bar=QProgressBar();self.stage_bar.setRange(0,100);self.stage_bar.setValue(0);self.stage_bar.setTextVisible(False);lv.addWidget(self.stage_bar)
        self.preview=PlatePreview();lv.addWidget(self.preview,4)
        self.review_slider=QSlider(Qt.Orientation.Horizontal);self.review_slider.setEnabled(False);self.review_slider.hide()
        self.review_slider.setToolTip("Scrub solved frames: cyan = tracked feature, yellow = reprojection residual (x4)")
        self.review_slider.valueChanged.connect(self.show_review);lv.addWidget(self.review_slider)
        self.preview_caption=QLabel("Tracking preview");self.preview_caption.setObjectName("note");lv.addWidget(self.preview_caption)
        self.log=QPlainTextEdit();self.log.setReadOnly(True);self.log.setAcceptDrops(False);self.log.setMaximumBlockCount(10000)
        self.log.setPlaceholderText("Open a plate folder, choose a solve mode and press Solve.\nProgress and reconstruction statistics will appear here.")
        lv.addWidget(self.log,1)
        self.log.setMaximumHeight(150)
        split.addWidget(left)
        self.side=QWidget();self.side.setObjectName("side");self.side.setMinimumWidth(300)
        side_layout=QVBoxLayout(self.side);side_layout.setContentsMargins(0,0,0,0);side_layout.setSpacing(0)
        scroll=QScrollArea();scroll.setObjectName("side");scroll.setWidgetResizable(True)
        side_layout.addWidget(scroll,1)
        inner=QWidget();inner.setObjectName("sideInner");sv=QVBoxLayout(inner);sv.setContentsMargins(8,8,8,8);sv.setSpacing(6)
        sec=self.section(sv,"PLATES")
        self.plates=self.path_field(sec,"Plate folder or sequence","plates","folder")
        self.selected_label=QLabel("All supported images in folder");self.selected_label.setObjectName("note");self.selected_label.setWordWrap(True);sec.addWidget(self.selected_label)
        saved=self.prefs.get("selection")
        if isinstance(saved,list) and saved and all(isinstance(n,str) for n in saved):
            self.selection=saved;self.selected_label.setText(f"{len(saved)} selected frames · {saved[0]}")
        self.plates.textChanged.connect(self.clear_selection)
        self.stills=QCheckBox("Unordered photos");sec.addWidget(self.stills)
        self.auto_exposure=QCheckBox("Auto exposure for tracking proxies (EXR)");self.auto_exposure.setChecked(bool(self.prefs.get("auto_exposure",True)));sec.addWidget(self.auto_exposure)
        self.auto_exposure.setToolTip("One exposure for the whole shot so dark or bright plates still give features. Plates are never modified.")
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
        grid=QGridLayout();grid.setHorizontalSpacing(8);grid.setVerticalSpacing(6)
        self.quality=QComboBox();self.quality.addItems(["Fast","Balanced","High"])
        self.quality.setCurrentText(self.prefs.get("quality","Balanced") if self.prefs.get("quality") in ("Fast","Balanced","High") else "Balanced")
        self.quality.setToolTip("Feature density. Fast: 3000 features at 1600 px · Balanced: 4096 at 2400 px · High: 8192 at 3200 px")
        self.solver=QComboBox();self.solver.addItems(["Incremental","Global"])
        self.solver.setCurrentText(self.prefs.get("solver","Incremental") if self.prefs.get("solver") in ("Incremental","Global") else "Incremental")
        self.solver.setToolTip("Incremental is the robust default. Global (GLOMAP) is faster on long shots and falls back to incremental.")
        for row,(label,widget) in enumerate((("Quality",self.quality),("Solver",self.solver))):
            l=QLabel(label);l.setObjectName("rowLabel");grid.addWidget(l,row,0);grid.addWidget(widget,row,1)
        grid.setColumnStretch(1,1);sec.addLayout(grid)
        self.keyframes=QCheckBox("Solve keyframes first (long shots)");self.keyframes.setChecked(bool(self.prefs.get("keyframes",True)));sec.addWidget(self.keyframes)
        self.keyframes.setToolTip("Shots over 48 frames: solve ~40 evenly spaced frames, then register the rest. Faster and more stable.")
        self.exact=QCheckBox("Exact matching (slow)");self.exact.setChecked(bool(self.prefs.get("exact_matching",False)));sec.addWidget(self.exact)
        self.exact.setToolTip("Brute-force CPU matching. Fast matching already falls back to exact automatically if it fails.")
        self.cpu=QCheckBox("Force CPU");self.cpu.setChecked(bool(self.prefs.get("force_cpu",False)));sec.addWidget(self.cpu)
        self.cuda_button=QPushButton();self.cuda_button.clicked.connect(lambda:self.install_engine("cuda"));sec.addWidget(self.cuda_button)
        self.cuda_note=QLabel();self.cuda_note.setWordWrap(True);self.cuda_note.setObjectName("note");sec.addWidget(self.cuda_note)
        sec=self.section(sv,"LENS")
        self.lens_known=QCheckBox("Known lens");self.lens_known.setChecked(bool(self.prefs.get("lens_known",False)));sec.addWidget(self.lens_known)
        self.lens_known.setToolTip("Low-parallax shots cannot separate focal length from depth. A known lens makes the camera reliable.")
        grid=QGridLayout();grid.setHorizontalSpacing(8);grid.setVerticalSpacing(6)
        self.focal_mm=QDoubleSpinBox();self.focal_mm.setRange(1,2000);self.focal_mm.setDecimals(2);self.focal_mm.setSuffix(" mm")
        self.focal_mm.setValue(float(self.prefs.get("focal_mm",35.0)))
        self.sensor_mm=QDoubleSpinBox();self.sensor_mm.setRange(1,100);self.sensor_mm.setDecimals(3);self.sensor_mm.setSuffix(" mm")
        self.sensor_mm.setValue(float(self.prefs.get("sensor_mm",36.0)))
        self.sensor_mm.setToolTip("Film back width covered by the plate's display window (e.g. full frame 36, Super 35 ~24.9, ARRI Alexa 35 open gate 27.99)")
        for row,(label,widget) in enumerate((("Focal length",self.focal_mm),("Sensor width",self.sensor_mm))):
            l=QLabel(label);l.setObjectName("rowLabel");grid.addWidget(l,row,0);grid.addWidget(widget,row,1)
        grid.setColumnStretch(1,1);sec.addLayout(grid)
        self.refine_lens=QCheckBox("Refine focal from plates");self.refine_lens.setChecked(bool(self.prefs.get("refine_lens",False)));sec.addWidget(self.refine_lens)
        self.lens_note=QLabel("Locked focal; distortion is still solved. Guided Solve uses its reference camera instead.")
        self.lens_note.setWordWrap(True);self.lens_note.setObjectName("note");sec.addWidget(self.lens_note)
        self.lens_widgets=(self.focal_mm,self.sensor_mm,self.refine_lens)
        self.lens_known.toggled.connect(lambda *_:self.update_mode());self.update_mode()
        sec=self.section(sv,"FOREGROUND MASKS")
        self.mask=QCheckBox("Exclude people / vehicles / animals");self.mask.setChecked(bool(self.prefs.get("mask_foreground",False)));sec.addWidget(self.mask)
        self.mask_rotate=QCheckBox("Rotate mask input 180°");self.mask_rotate.setChecked(bool(self.prefs.get("mask_rotate",False)));sec.addWidget(self.mask_rotate)
        self.mask_rotate.setToolTip("For upside-down plates; masks are rotated back. Original plates and cameras stay unchanged.")
        self.mask_button=QPushButton();self.mask_button.clicked.connect(lambda:self.install_engine("mask"));sec.addWidget(self.mask_button)
        self.mask_note=QLabel("Red overlay = excluded from tracking. Class-based, not motion detection.");self.mask_note.setWordWrap(True);self.mask_note.setObjectName("note");sec.addWidget(self.mask_note)
        self.cpu.toggled.connect(self.refresh_engines);self.mask.toggled.connect(self.refresh_engines)
        self.refresh_engines()
        sec=self.section(sv,"OUTPUT")
        self.output=self.path_field(sec,"New output folder","output","output")
        note=QLabel("Exports Nuke (.nk + .chan), 3ds Max (.ms), points (OBJ/PLY), cameras.json and per-frame review images.");note.setObjectName("note");note.setWordWrap(True);sec.addWidget(note)
        sv.addStretch(1)
        scroll.setWidget(inner)
        controls=QVBoxLayout();controls.setContentsMargins(10,6,10,10);controls.setSpacing(6)
        self.start=QPushButton("Solve");self.start.setObjectName("primary");self.start.clicked.connect(self.run);controls.addWidget(self.start)
        self.stop=QPushButton("Stop");self.stop.setObjectName("danger");self.stop.setEnabled(False);self.stop.clicked.connect(self.cancel);controls.addWidget(self.stop)
        side_layout.addLayout(controls)
        split.addWidget(self.side);split.setStretchFactor(0,1);split.setStretchFactor(1,0);split.setSizes([710,330])
        bottom=QFrame();bottom.setObjectName("statusbar")
        b=QHBoxLayout(bottom);b.setContentsMargins(10,5,10,5)
        self.status=QLabel("Ready");self.status.setObjectName("status");b.addWidget(self.status,1)
        self.progress=QProgressBar();self.progress.setRange(0,0);self.progress.setFixedWidth(100);self.progress.hide();b.addWidget(self.progress)
        ver=QLabel("v"+__version__);ver.setObjectName("info");b.addWidget(ver);outer.addWidget(bottom)
        self.menu=QMenu(self)
        self.check_action=self.menu.addAction("Check for updates…",lambda:self.check(True))
        self.auto=QAction("Check for updates automatically",self,checkable=True)
        self.auto.setChecked(bool(self.prefs.get("automatic_updates",False)));self.auto.toggled.connect(self.save);self.menu.addAction(self.auto)
        self.menu.addSeparator()
        self.menu.addAction("About Matchmove Lite Fast…",self.about)

    def about(self):
        box=QMessageBox(self)
        box.setWindowTitle("About Matchmove Lite Fast")
        box.setIconPixmap(theme.app_icon().pixmap(64,64))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(f"<h2>Matchmove Lite Fast</h2><p>Version {__version__} · Windows portable</p>"
                    "<p>Camera Tracking + Matchmove + Scene Reconstruction</p>"
                    "<p>Created by <b>Javi Bravo</b></p>"
                    '<p>Powered by <a href="https://colmap.github.io/">COLMAP</a> / PyCOLMAP<br>'
                    '<a href="https://github.com/javibravo-vfx/MatchmoveLiteFast">GitHub · Source &amp; releases</a></p>')
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    def refresh_engines(self,*_):
        gpu=engines.cuda_path(self.data)
        model=engines.mask_path(self.data)
        self.cuda_button.setText("CUDA engine installed" if gpu else "Download CUDA engine · 415 MB")
        self.cuda_button.setEnabled(not gpu and os.name=="nt" and not (self.busy or self.process))
        self.cuda_note.setText("CPU forced" if self.cpu.isChecked() else
                               "CUDA SIFT · CPU camera solve" if gpu else "CPU · CUDA engine optional")
        self.mask_button.setText("Mask model installed" if model else "Download mask model · 172 MB")
        self.mask_button.setEnabled(not model and not (self.busy or self.process))
        self.mask_rotate.setEnabled(self.mask.isChecked() and not (self.busy or self.process))

    def install_engine(self,kind):
        if self.busy or self.process:return
        name="COLMAP CUDA" if kind=="cuda" else "DETR foreground masks"
        if QMessageBox.question(self,"Download optional engine",f"Download {name} to the portable data folder?")!=QMessageBox.StandardButton.Yes:return
        self.busy=True;self.working(True,f"Downloading {name}…")
        def download():
            return engines.install(self.data,kind,lambda done,total:self.download_updates.put((name,done,total)))
        self.background("engine",download,kind)

    def update_mode(self):
        enabled=self.mode.checkedId()==1
        self.guide_label.setEnabled(enabled)
        for i in range(self.guide_group.count()):self.guide_group.itemAt(i).widget().setEnabled(enabled)
        if hasattr(self,"lens_known"):
            idle=not (self.busy or self.process is not None)
            self.lens_known.setEnabled(not enabled and idle)
            for w in self.lens_widgets:w.setEnabled(not enabled and idle and self.lens_known.isChecked())

    def show_menu(self):
        self.menu.popup(self.gear.mapToGlobal(QPoint(0,self.gear.height())))

    def browse(self,field,kind):
        if kind=="guide": path,_=QFileDialog.getOpenFileName(self,"Reference camera",field.text(),"Camera JSON (*.json)")
        elif kind=="output":
            parent=QFileDialog.getExistingDirectory(self,"Select parent folder for solve",field.text())
            path=str(Path(parent)/"matchmove_solve") if parent else ""
        else:path=QFileDialog.getExistingDirectory(self,"Open plate folder",field.text())
        if path:
            if field is self.plates:self.select_paths([path])
            else:field.setText(path)

    def clear_selection(self,*_):
        self.selection=None
        self.drop_token+=1
        self.selected_label.setText("All supported images in folder")

    def select_paths(self,paths):
        if self.process is not None or self.busy:return
        from .plates import sequence_from_drop, EXT, natural_key, read_plate
        try:folder,selected=sequence_from_drop(paths)
        except (OSError,ValueError) as e:
            QMessageBox.warning(self,"Plates",str(e));return
        self.plates.setText(str(folder))
        self.clear_selection();self.clear_review()
        if selected is not None:
            self.selection=[p.name for p in selected]
            self.selected_label.setText(f"{len(selected)} selected frames · {selected[0].name}" if selected else "No matching frames")
        token=self.drop_token
        def preview():
            try:
                import io
                from PIL import Image
                candidates=selected if selected is not None else sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXT),key=natural_key)
                if not candidates:return
                rgb,_,_=read_plate(candidates[0],"acescg",0)
                im=Image.fromarray(rgb);im.thumbnail((960,600))
                data=io.BytesIO();im.save(data,"PNG")
                self.drop_queue.put((token,candidates[0].name,data.getvalue()))
            except Exception:pass
        threading.Thread(target=preview,daemon=True).start()

    def open_files(self):
        files,_=QFileDialog.getOpenFileNames(self,"Open plates",self.plates.text(),"Images (*.exr *.png *.jpg *.jpeg *.tif *.tiff)")
        if files:self.select_paths(files)

    def dragEnterEvent(self,event):
        if self.process is None and not self.busy and event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):event.acceptProposedAction()
    def dropEvent(self,event):
        self.select_paths([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
        event.acceptProposedAction()

    def save(self,*_):
        try:
            self.data.mkdir(exist_ok=True)
            self.settings.write_text(json.dumps({"plates":self.plates.text(),"output":self.output.text(),"guide":self.guide.text(),"mode":self.mode.checkedButton().text(),"automatic_updates":self.auto.isChecked(),"selection":self.selection,"force_cpu":self.cpu.isChecked(),"mask_foreground":self.mask.isChecked(),"mask_rotate":self.mask_rotate.isChecked(),"quality":self.quality.currentText(),"solver":self.solver.currentText(),"keyframes":self.keyframes.isChecked(),"exact_matching":self.exact.isChecked(),"auto_exposure":self.auto_exposure.isChecked(),"lens_known":self.lens_known.isChecked(),"focal_mm":self.focal_mm.value(),"sensor_mm":self.sensor_mm.value(),"refine_lens":self.refine_lens.isChecked()},indent=2),encoding="utf-8")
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
        self.plates.setEnabled(not active);self.output.setEnabled(not active)
        self.open_btn.setEnabled(not active);self.open_files_btn.setEnabled(not active)
        self.cpu.setEnabled(not active);self.mask.setEnabled(not active)
        for w in (self.quality,self.solver,self.keyframes,self.exact,self.auto_exposure,self.stills):w.setEnabled(not active)
        self.update_mode()
        self.refresh_engines()
        if active:self.cuda_button.setEnabled(False);self.mask_button.setEnabled(False);self.mask_rotate.setEnabled(False)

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
        opts+=["--quality",self.quality.currentText().lower(),"--solver",self.solver.currentText().lower()]
        if not self.keyframes.isChecked():opts.append("--no-keyframes")
        if self.exact.isChecked():opts.append("--exact-matching")
        if self.auto_exposure.isChecked():opts+=["--exposure","auto"]
        if self.mode.checkedId()==0 and self.lens_known.isChecked():
            opts+=["--focal-mm",f"{self.focal_mm.value():g}","--sensor-mm",f"{self.sensor_mm.value():g}"]
            if self.refine_lens.isChecked():opts.append("--refine-lens")
        if self.cpu.isChecked():opts.append("--cpu")
        elif os.name=="nt" and (gpu:=engines.cuda_path(self.data)):opts.extend(["--cuda-engine",str(gpu)])
        if self.mask.isChecked():
            model=engines.mask_path(self.data)
            if not model:
                QMessageBox.information(self,"Foreground masks","Download the mask model first or disable foreground masks.")
                return
            opts.extend(["--mask-model",str(model)])
            if self.mask_rotate.isChecked():opts.append("--mask-rotate")
        self.save();self.log.clear()
        self.drop_token+=1
        self.preview.clear();self.preview_caption.setText("Tracking preview");self.clear_review()
        self.phase="Preparing plates";self.phase_label.setText(self.phase)
        self.detail.setText("Opening plates…");self.stage_bar.setRange(0,0)
        self.started=time.monotonic();self.cancelled=False;self.finish_deadline=None
        self.monitor_queue=queue.Queue()
        try:
            self.data.mkdir(exist_ok=True)
            fd,name=tempfile.mkstemp(prefix="solve-",suffix=".log",dir=self.data)
            os.close(fd);self.log_path=Path(name);self.position=0
            self.selection_path=None
            if self.selection is not None:
                self.selection_path=self.log_path.with_suffix(".selection.json")
                self.selection_path.write_text(json.dumps(self.selection),encoding="utf-8")
                opts.extend(["--selection",str(self.selection_path)])
            cmd=[sys.executable] if self.packed else [sys.executable,"-m","mlf.launcher"]
            self.process=subprocess.Popen(cmd+["--worker",str(self.log_path),*opts],cwd=self.app_dir,start_new_session=os.name!="nt")
        except OSError as e:
            self.phase_label.setText("Could not start solve");self.stage_bar.setRange(0,1);self.stage_bar.setValue(0)
            QMessageBox.warning(self,"Solve",str(e));return
        self.working(True,"Preparing plates…");self.stop.setEnabled(True)
        self.monitor_stop=threading.Event()
        self.monitor_done=threading.Event()
        stop=self.monitor_stop;done=self.monitor_done;q=self.monitor_queue;reader=Reader(Path(output).resolve())
        def monitor():
            while True:
                try:q.put(reader.poll())
                except Exception:pass
                if stop.wait(.85):
                    try:q.put(reader.poll())
                    except Exception:pass
                    done.set();return
        threading.Thread(target=monitor,daemon=True).start()

    def cancel(self):
        process=self.process
        if process is None or process.poll() is not None:return
        if QMessageBox.question(self,"Stop solve","Stop this solve? Partial files will remain in the output folder and are not a finished reconstruction.")!=QMessageBox.StandardButton.Yes:return
        if self.process is not process or process.poll() is not None:return
        try:
            if os.name=="nt":
                result=subprocess.run(["taskkill","/PID",str(process.pid),"/T","/F"],capture_output=True,creationflags=0x08000000)
                if result.returncode and process.poll() is None:raise OSError("Could not terminate the solve process tree")
            else:
                import signal
                os.killpg(process.pid,signal.SIGTERM)
            self.cancelled=True;self.stop.setEnabled(False)
            self.status.setText("Stopping…")
        except OSError as e:QMessageBox.warning(self,"Stop",str(e))

    def show_progress(self,state):
        if not state:return
        phase=state.get("stage",self.phase);self.phase=phase
        self.phase_label.setText(phase)
        names=["Prepare","Mask","Features","Match","Solve","Export"]
        stages=list(STAGES)
        if not self.mask.isChecked():names.pop(1);stages.pop(1)
        if phase in stages:
            idx=stages.index(phase)
            self.steps.setText("  ›  ".join(("✓ "+n if i<idx else "● "+n if i==idx else n) for i,n in enumerate(names)))
        done,total=state.get("done"),state.get("total")
        if phase in ("Preparing plates","Masking foreground","Extracting features") and total and done is not None:
            self.stage_bar.setRange(0,total);self.stage_bar.setValue(min(done,total))
        elif phase=="Matching features" and state.get("matching")=="Exhaustive" and state.get("requested",0)>1 and state.get("matched") is not None:
            pairs=state["requested"]*(state["requested"]-1)//2
            self.stage_bar.setRange(0,pairs);self.stage_bar.setValue(min(state["matched"],pairs))
        elif phase=="Complete":
            self.stage_bar.setRange(0,1);self.stage_bar.setValue(1)
        else:self.stage_bar.setRange(0,0)
        parts=[]
        if phase in ("Preparing plates","Masking foreground","Extracting features") and total and done is not None:parts.append(f"{done}/{total} frames")
        if state.get("device"):parts.append(state["device"])
        if phase=="Masking foreground" and "masked_pct" in state:parts.append(f"{state['masked_pct']}% excluded")
        if phase in ("Matching features","Solving cameras") and state.get("attempt"):parts.append(state["attempt"])
        if phase=="Matching features":
            parts.append(state.get("matching","")+" matching")
            if state.get("matched") is not None:
                suffix=f"/{state['requested']*(state['requested']-1)//2:,}" if state.get("matching")=="Exhaustive" and state.get("requested",0)>1 else ""
                parts.append(f"{state['matched']:,}{suffix} pairs stored")
            if state.get("verified") is not None:parts.append(f"{state['verified']:,} verified")
            if state.get("retry_pairs") and state.get("attempt")=="Wide-baseline retry":parts.append(f"{state['retry_pairs']} candidate pairs")
        if phase=="Solving cameras" and state.get("mapping_updates") is not None:parts.append(f"{state['mapping_updates']} mapping updates (current model)")
        if phase in ("Exporting","Complete") and "registered" in state:parts.append(f"{state['registered']} registered · {state['points']:,} 3D points")
        if phase=="Complete" and state.get("worst_error") is not None:parts.append(f"worst frame {state.get('worst_source')} · {state['worst_error']:.2f} px")
        if state.get("error"):parts.append(state["error"])
        self.detail.setText("  ·  ".join(parts) or state.get("activity","Working…"))
        if state.get("preview"):
            self.preview.set_preview(state["preview"]);self.preview_caption.setText(state.get("preview_label","Tracking preview"))
        if state.get("native_log"):
            self.log.moveCursor(QTextCursor.MoveOperation.End);self.log.insertPlainText(state["native_log"]+"\n");self.log.ensureCursorVisible()

    def drain_progress(self):
        while True:
            try:state=self.monitor_queue.get_nowait()
            except queue.Empty:break
            self.show_progress(state)
        if self.process is not None and not self.cancelled:
            secs=int(time.monotonic()-self.started)
            self.status.setText(f"{self.phase}  ·  {secs//60:02d}:{secs%60:02d}")

    def poll_solve(self):
        code=self.process.poll()
        try:
            with self.log_path.open("r",encoding="utf-8",errors="replace") as f:
                f.seek(self.position);chunk=f.read();self.position=f.tell()
            if chunk:
                self.log.moveCursor(QTextCursor.MoveOperation.End);self.log.insertPlainText(chunk);self.log.ensureCursorVisible()
        except OSError: pass
        if code is None:return
        if self.monitor_stop:self.monitor_stop.set()
        if self.finish_deadline is None:self.finish_deadline=time.monotonic()+3
        if self.monitor_done and not self.monitor_done.is_set() and time.monotonic()<self.finish_deadline:return
        self.drain_progress()
        result="Stopped — partial files retained" if self.cancelled else "Solve complete" if code==0 else "Partial solve — check output" if code==2 else f"Solve failed ({code})"
        self.working(False,result);self.phase_label.setText(result);self.stop.setEnabled(False)
        self.stage_bar.setRange(0,1);self.stage_bar.setValue(1 if code==0 and not self.cancelled else 0)
        if self.selection_path:
            try:self.selection_path.unlink()
            except OSError:pass
        try:self.log_path.unlink()
        except OSError:pass
        self.process=None
        self.refresh_engines();self.update_mode()
        if code in (0,2) and not self.cancelled:self.load_review(Path(self.output.text()))

    def clear_review(self):
        self.review_files=[];self.review_errors={};self.review_dir=None
        self.review_slider.blockSignals(True);self.review_slider.setRange(0,0);self.review_slider.blockSignals(False)
        self.review_slider.setEnabled(False);self.review_slider.hide()

    def load_review(self,job):
        try:
            data=json.loads((job/"cameras.json").read_text(encoding="utf-8"))
            frames=sorted(data["frames"],key=lambda f:f["proxy"])
        except (OSError,ValueError,KeyError):return
        files=[];errors={}
        for f in frames:
            path=job/"review"/(Path(f["proxy"]).stem+".jpg")
            if path.is_file():
                files.append((path,f.get("source",f["proxy"])));errors[str(path)]=f.get("reprojection_error_px")
        if not files:return
        self.review_files=files;self.review_errors=errors;self.review_dir=job
        worst=max(range(len(files)),key=lambda i:errors[str(files[i][0])] or 0)
        self.review_slider.blockSignals(True);self.review_slider.setRange(0,len(files)-1);self.review_slider.setValue(worst);self.review_slider.blockSignals(False)
        self.review_slider.setEnabled(True);self.review_slider.show();self.show_review(worst)

    def show_review(self,index):
        if not (0<=index<len(self.review_files)):return
        path,source=self.review_files[index]
        self.preview.set_file(path)
        err=self.review_errors.get(str(path))
        self.preview_caption.setText(f"Review {index+1}/{len(self.review_files)} · {source}"+(f" · {err:.2f} px mean error" if err is not None else "")+" · yellow = residual x4")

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
        try:
            token,name,data=self.drop_queue.get_nowait()
            if self.process is None and token==self.drop_token:
                self.preview.set_preview(data);self.preview_caption.setText(name)
        except queue.Empty:pass
        if self.process is not None:
            self.drain_progress();self.poll_solve()
        latest=None
        while True:
            try:latest=self.download_updates.get_nowait()
            except queue.Empty:break
        if latest and self.busy:
            name,done,total=latest
            self.status.setText(f"Downloading {name} · {done*100//total}%")
        try:kind,result,error,ctx=self.jobs.get_nowait()
        except queue.Empty:return
        if kind=="engine":
            self.busy=False;self.working(False,"Ready")
            if error:QMessageBox.warning(self,"Engine download",error)
            else:
                if ctx=="mask":self.mask.setChecked(True)
                self.refresh_engines();self.save()
                QMessageBox.information(self,"Engine download","Engine installed in the portable data folder.")
            return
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
