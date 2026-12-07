"""Windows service host for the engine helper. Does not start the tunnel at boot."""

from __future__ import annotations

import sys

import servicemanager
import win32event
import win32service
import win32serviceutil

from engine_helper import serve
from helper_protocol import SERVICE_DISPLAY, SERVICE_NAME


class CascadeEngineService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = SERVICE_DISPLAY
    _svc_description_ = "DarkM cascade-client engine IPC. Does not connect until the GUI asks."

    def __init__(self, args) -> None:
        win32serviceutil.ServiceFramework.__init__(self, args)
        self._stop = win32event.CreateEvent(None, 0, 0, None)

    def SvcStop(self) -> None:
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        win32event.SetEvent(self._stop)

    def SvcDoRun(self) -> None:
        serve()


def service_main() -> int:
    if "--console" in sys.argv:
        return serve()
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(CascadeEngineService)
    servicemanager.StartServiceCtrlDispatcher()
    return 0
