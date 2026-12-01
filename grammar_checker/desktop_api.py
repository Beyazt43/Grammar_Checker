"""Nonblocking Qt client for the authenticated loopback API."""

import json

from PySide6.QtCore import QByteArray, QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest


class DesktopApi(QObject):
    finished = Signal(int, object, str)

    def __init__(self, port: int, token: str, parent: QObject | None = None):
        super().__init__(parent)
        self._origin = f"http://127.0.0.1:{port}"
        self._authorization = f"Bearer {token}".encode("ascii")
        self._network = QNetworkAccessManager(self)
        self._network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._network.setRedirectPolicy(QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        self._network.setTransferTimeout(70_000)
        self._sequence = 0
        self._pending: dict[int, QNetworkReply] = {}

    def send(self, action: str, payload: dict | None = None) -> int:
        path = {"health": "/health", "check": "/check", "apply": "/apply"}[action]
        request = QNetworkRequest(QUrl(self._origin + path))
        request.setRawHeader(b"Authorization", self._authorization)
        request.setRawHeader(b"Accept", b"application/json")
        request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                             QNetworkRequest.CacheLoadControl.AlwaysNetwork)
        request.setAttribute(QNetworkRequest.Attribute.CacheSaveControlAttribute, False)
        if payload is None:
            reply = self._network.get(request)
        else:
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            reply = self._network.post(request, QByteArray(json.dumps(payload).encode("utf-8")))
        self._sequence += 1
        request_id = self._sequence
        self._pending[request_id] = reply
        reply.finished.connect(lambda: self._receive(request_id, reply))
        return request_id

    def cancel(self, request_id: int) -> None:
        reply = self._pending.pop(request_id, None)
        if reply is not None:
            reply.abort()

    def _receive(self, request_id: int, reply: QNetworkReply) -> None:
        try:
            if self._pending.pop(request_id, None) is None:
                return
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status != 200:
                message = {
                    401: "The local API rejected this session token.",
                    409: "This review has expired. Check the text again.",
                    413: "This passage is too large. Try a shorter section.",
                    422: "The local API could not use this text or selection.",
                }.get(status, "The local API is unavailable. Start it and retry." if status is None
                      else f"The local API returned HTTP {status}.")
                self.finished.emit(request_id, None, message)
                return
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self.finished.emit(request_id, None, "The local API response was interrupted. Retry the check.")
                return
            try:
                data = json.loads(bytes(reply.readAll()))
            except (ValueError, RecursionError):
                data = None
            self.finished.emit(request_id, data, "" if isinstance(data, dict) else
                               "The local API returned an invalid response.")
        finally:
            reply.deleteLater()
