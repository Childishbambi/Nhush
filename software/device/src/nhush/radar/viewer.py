"""Qt waveform viewer. The recorder publishes only its latest recorded frame."""

import signal

import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtWidgets

from .dreamhat import first_chirp


def run_viewer(recording, worker, stop):
    app = pg.mkQApp("DreamHAT+ Capture")
    window = QtWidgets.QWidget()
    window.setWindowTitle("DreamHAT+ Capture")
    window.resize(900, 560)
    layout = QtWidgets.QVBoxLayout(window)

    path = QtWidgets.QLabel()
    path.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    path.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    path.setWordWrap(True)
    path.setText(str(recording.path))
    layout.addWidget(path)

    plot = pg.PlotWidget(background="#142024")
    plot.setLabel("left", "ADC counts")
    plot.setLabel("bottom", "Sample index")
    plot.showGrid(x=True, y=True, alpha=0.25)
    plot.addLegend(offset=(-10, 10), colCount=3, labelTextColor="#dce8eb", brush="#142024")
    samples = recording.profile.samples_per_chirp
    plot.setXRange(0, samples - 1, padding=0)
    pen_style = QtCore.Qt.PenStyle
    traces = [
        plot.plot(name=f"RX{channel}", pen=pg.mkPen(color, width=2, style=style))
        for channel, (color, style) in enumerate(
            [("#71c9f6", pen_style.SolidLine), ("#ffb96e", pen_style.DashLine),
             ("#f6a4df", pen_style.DotLine)],
            start=1,
        )
    ]
    layout.addWidget(plot, stretch=1)
    status = QtWidgets.QLabel("Waiting for radar   |   Frames recorded 0   |   Missing sequence frames 0")
    layout.addWidget(status)

    displayed = None
    interrupted = False

    def interrupt(*_):
        nonlocal interrupted
        interrupted = True

    def redraw():
        nonlocal displayed
        if interrupted:
            stop.set()
        progress = recording.progress
        if progress.latest is not displayed:
            displayed = progress.latest
            for trace, counts in zip(traces, first_chirp(displayed, samples)):
                trace.setData(counts)
        state = "Stopping" if stop.is_set() else "Recording" if progress.frames else "Waiting for radar"
        status.setText(
            f"{state}   |   Frames recorded {progress.frames:,}   |   Missing sequence frames {progress.gaps:,}"
        )
        if not worker.is_alive():
            app.quit()

    timer = QtCore.QTimer(window)
    timer.timeout.connect(redraw)
    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        window.show()
        worker.start()
        timer.start(50)
        app.exec()
    finally:
        timer.stop()
        stop.set()
        if worker.ident is not None:
            worker.join()
        signal.signal(signal.SIGINT, previous)
