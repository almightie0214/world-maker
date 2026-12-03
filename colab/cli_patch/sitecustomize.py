"""`colab exec`에만 얹는 google-colab-cli 패치. colabcli.spawn이 PYTHONPATH로 이 폴더를 넣는다.

jupyter_kernel_client(0.9.0, CLI 0.7.5·0.8.0이 고정. 1.0.4도 같음)의 websocket 클라이언트는
  - 재연결하지 않는다 (reconnect_interval 기본 0, CLI는 값을 넘기지 않음).
  - 끊겨도 execute_interactive의 대기를 깨우지 않아, --timeout(48h)까지 출력 없이 멈춰 있다.
11/30: 이 때문에 등록 뒤 exec 로그가 끊기면 런타임이 사라진 원인을 남길 길이 없다.
재연결 중에는 on_close가 불리지 않는다. on_close는 재연결 없이 끝날 때만 불리고, 그때 대기를 깨워
CLI가 "Connection was lost."로 끝나게 한다(멈춰 있는 대신).

ponytail: 상위가 고치면 이 폴더를 지운다. 대상이 바뀌어 패치가 안 붙으면 한 줄 남기고 패치 없이 돈다.
"""

import sys

RECONNECT_SECONDS = 5

try:
    from jupyter_kernel_client import wsclient

    _cls = wsclient.KernelWebSocketClient
    _init, _close = _cls.__init__, _cls._on_close

    def __init__(self, *args, **kwargs):
        _init(self, *args, **kwargs)
        self.reconnect_interval = self.reconnect_interval or RECONNECT_SECONDS

    def _on_close(self, *args, **kwargs):
        _close(self, *args, **kwargs)
        self._message_received.set()

    _cls.__init__, _cls._on_close = __init__, _on_close
    print(f"[wm] colab CLI 패치: websocket 끊기면 {RECONNECT_SECONDS}초 뒤 재연결, 닫히면 exec 종료",
          file=sys.stderr, flush=True)
except Exception as e:  # noqa: BLE001 — 패치가 CLI를 깨면 안 된다
    print(f"[wm] colab CLI 패치 못 붙임 — 패치 없이 실행: {e!r}", file=sys.stderr, flush=True)
