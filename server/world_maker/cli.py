"""world-maker 명령줄.

    world-maker serve [--bind local|tailnet|<IP>] [--port 8765]
    world-maker token [user|agent|runtime] [--rotate]
    world-maker notebook  # GPU 세션용 Colab 노트북 하나 생성
    world-maker colab up [--gpu G] | stop --name <런타임 이름>
    world-maker gen-config --profile krea2 --name canon_v2 --trigger canon --dataset /content/train-canon-v2 \
        --steps 1600 --sample "canon, woman, black bob hair, mole under left eye, ..." --anchor woman --anchor mole
"""

from __future__ import annotations

import argparse
import ipaddress
import shutil
import socket
import subprocess
import sys

from .config import ROLES, Config


def tailnet_ip() -> str:
    exe = shutil.which("tailscale")
    if not exe:
        sys.exit("tailscale CLI 가 없습니다. Tailscale 을 설치하고 로그인하세요.")
    out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True)
    ip = out.stdout.strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else ""
    if not ip:
        sys.exit(f"tailnet IP 를 얻지 못했습니다: {out.stderr.strip()}")
    return ip


def resolve_bind(bind: str) -> str:
    if bind == "local":
        return "127.0.0.1"
    if bind == "tailnet":
        return tailnet_ip()
    try:
        ip = ipaddress.ip_address(bind)
    except ValueError:
        sys.exit(f"--bind 는 local, tailnet 또는 IP 주소: {bind!r}")
    if ip.is_unspecified:
        sys.exit("모든 인터페이스(0.0.0.0/::) 바인딩은 허용하지 않습니다. tailnet 또는 local 을 쓰세요.")
    if not (ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10")
            or ip in ipaddress.ip_network("fd7a:115c:a1e0::/48")):
        sys.exit(f"{ip} 는 루프백도 tailnet(100.64.0.0/10) 주소도 아닙니다.")
    return str(ip)


def server_urls(host: str, port: int) -> tuple[str, str | None]:
    """(서버 주소, 런타임이 세션을 등록하러 올 주소). 루프백에만 열었으면 런타임이 닿지 못하므로 뒤는 None."""
    ip = ipaddress.ip_address(host)
    url = f"http://{f'[{ip}]' if ip.version == 6 else ip}:{port}"
    return url, None if ip.is_loopback else url


def cmd_serve(args) -> None:
    import uvicorn

    from .app import AppServer, create_app
    from .core import World
    from .webbuild import ensure_web_build

    cfg = Config.load(args.home)
    host = resolve_bind(args.bind)
    web_build = ensure_web_build(cfg.web_dir)
    if web_build.ok:
        print("화면: 빌드함" if web_build.built else "화면: 소스가 같아 빌드 건너뜀")
    else:
        print(f"화면: 빌드 실패 — {web_build.error} · 기록: {web_build.log}")
    world = World(cfg)
    app = create_app(world, web_build=web_build)
    url, world.app_url = server_urls(host, args.port)
    print(f"world-maker {url}")
    print(f"  UI      : {url}/#token={cfg.token('user')}")
    print(f"  데이터  : {cfg.home}")
    print("  토큰    : world-maker token agent | runtime")
    # tailnet 바인딩이면 루프백도 같이 연다: tailscale serve 가 자기 tailnet IP 로는 프록시하지 못해
    # (요청이 멈춤) http://127.0.0.1:<port> 를 대상으로 삼아야 하기 때문.
    hosts = [host, "127.0.0.1"] if args.bind == "tailnet" else [host]
    socks = []
    for h in hosts:
        s = socket.socket(socket.AF_INET6 if ":" in h else socket.AF_INET)
        s.bind((h, args.port))
        socks.append(s)
    AppServer(uvicorn.Config(app, log_level="warning")).run(sockets=socks)


def cmd_token(args) -> None:
    cfg = Config.load(args.home)
    print(cfg.token(args.role, rotate=args.rotate))


def cmd_notebook(args) -> None:
    from .notebook import write_notebook
    print(f"생성: {write_notebook()}")


def cmd_colab(args) -> None:
    from . import colabcli
    cfg = Config.load(args.home)
    if args.action == "stop":
        if not args.name:
            sys.exit("비상 해제할 런타임 이름을 --name 으로 주세요.")
        sys.exit(colabcli.stop(cfg, args.name))
    try:
        sys.exit(colabcli.up(cfg, args.gpu, args.app_url or "http://127.0.0.1:8765"))
    except (ValueError, RuntimeError) as e:
        sys.exit(str(e))


def cmd_gen_config(args) -> None:
    """학습 설정 1회분. 공통·모델 프로필은 colab/visual.json, 실행 변수만 인자로. JSON은 YAML이기도 해서
    ai-toolkit에 config.yaml로 그대로 넘길 수 있다."""
    import json

    from . import visual
    try:
        config = visual.trainer_config(args.profile, trainer=args.trainer, name=args.name, trigger=args.trigger,
                                       dataset=args.dataset, output=args.output, steps=args.steps,
                                       save_every=args.save_every, seed=args.seed, samples=args.sample or [],
                                       anchors=args.anchor or [])
    except ValueError as e:
        sys.exit(f"설정을 만들지 않았습니다: {e}")
    text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"생성: {args.out}")
    else:
        print(text, end="")


def cmd_kiln(args) -> None:
    import json

    from .core import World
    cfg = Config.load(args.home)
    world = World(cfg)
    summary = world.packs.benchmark(args.pack)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(summary["markdown"], end="")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="world-maker")
    p.add_argument("--home", help="데이터 디렉터리 (기본: <repo>/.world-maker 또는 $WORLD_MAKER_HOME)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="제어판 서버 실행")
    s.add_argument("--bind", default="local", help="local(127.0.0.1) | tailnet | <IP>")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)

    t = sub.add_parser("token", help="역할별 API 토큰 출력")
    t.add_argument("role", nargs="?", default="agent", choices=ROLES)
    t.add_argument("--rotate", action="store_true", help="새 토큰 발급 (이전 토큰 무효, 서버 재시작 필요)")
    t.set_defaults(fn=cmd_token)

    n = sub.add_parser("notebook", help="GPU 세션용 Colab 노트북 생성")
    n.set_defaults(fn=cmd_notebook)

    c = sub.add_parser("colab", help="웹 없이 Colab CLI 로 런타임 띄우기/해제")
    c.add_argument("action", choices=["up", "stop"])
    from .colabcli import GPUS
    c.add_argument("--gpu", default="A100", choices=sorted(GPUS))
    c.add_argument("--name", help="비상 해제할 런타임 이름")
    c.add_argument("--app-url", default=None, help="접수할 서버 주소 (기본: http://127.0.0.1:8765)")
    c.set_defaults(fn=cmd_colab)

    g = sub.add_parser("gen-config", help="학습 설정 1회분 생성 (공통 + 모델 프로필 + 실행 변수, 샘플 앵커 검사)")
    g.add_argument("--profile", required=True, help="colab/visual.json profiles의 이름 (krea2, moss …)")
    g.add_argument("--trainer", default="ai-toolkit")
    g.add_argument("--name", required=True)
    g.add_argument("--trigger", required=True, help="trigger_word")
    g.add_argument("--dataset", required=True, help="folder_path (그림과 같은 이름의 .txt 캡션)")
    g.add_argument("--output", default="/content/output", help="training_folder")
    g.add_argument("--steps", type=int, required=True)
    g.add_argument("--save-every", type=int, default=250)
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--sample", action="append", help="샘플 프롬프트 (여러 번). 모두 트리거와 --anchor를 담아야 한다")
    g.add_argument("--anchor", action="append", help="샘플마다 있어야 하는 말 (성별·헤어·점 …, 여러 번)")
    g.add_argument("--out", help="파일로 저장 (없으면 화면에 출력)")
    g.set_defaults(fn=cmd_gen_config)

    k = sub.add_parser("kiln", help="파인튜닝(kiln) 벤치마크 요약 출력")
    k.add_argument("action", choices=["benchmark"])
    k.add_argument("pack", help="캐릭터 팩 id")
    k.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    k.set_defaults(fn=cmd_kiln)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
