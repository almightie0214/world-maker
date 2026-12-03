---
description: world-maker serve가 시작할 때 화면 소스 지문으로 빌드 여부를 정하고 current 파일 교체 한 번으로 게시하는 규칙, 실패 때 이전 화면 유지·안내 페이지·GET /ui-build
---

# 화면 자동 빌드와 내보내기

빌드 결과는 저장소에 올리지 않는다. 서버를 켤 때 화면 소스가 바뀌었을 때만 빌드하고, 빌드가 안 됐다는 이유로 서버 시작을 거부하지도 않는다(사람 결정).
이 책임은 `server/world_maker/webbuild.py`의 `ensure_web_build(web_dir, run=subprocess.run) -> WebBuild` 한 곳에 있다. 화면 코드의 지도는 [[web-ui-overview]].

## 결과 타입과 폴더

- `WebBuild(ok, built, error, log, dist)`: `ok`는 빌드 성공 또는 소스가 같아 건너뜀, `built`는 이번 시작에 새로 게시했는지, `dist`는 내보낼 폴더(없으면 `None`).
- web 폴더 아래 builds 폴더에 지문 이름의 폴더가 빌드 하나이고, 내보낼 빌드는 같은 폴더의 `current` 파일(지문 한 줄)이 정한다. builds 폴더·`build.log`·`node_modules`는 git이 무시한다(`.gitignore`).
- `web/vite.config.ts`의 기본 `outDir`은 builds 폴더 안의 `.check`로, gate의 `npm run build`가 쓰는 자리다. 서버는 `--outDir`로 따로 준다. Vite `base`는 `/ui/`다.

## 한 번의 실행 순서

1. **정리**: builds 폴더에서 `current`가 가리키는 폴더 말고는 모두 지운다(지난 빌드, 중단된 `.next-*`, 게시 중 남은 폴더). 지우기가 실패하면 기록에 남기고 넘어간다.
2. **지문**: `package.json`·`package-lock.json`·`vite.config.ts`·`tsconfig.json`·`index.html`과 `src/` 아래 모든 파일의 (상대 경로, 내용) SHA-256(`_fingerprint`). `current`가 이 지문이고 `index.html`이 있으면 빌드하지 않는다.
3. **npm 찾기**: `shutil.which("npm")`, 없으면 실패("npm 없음").
4. **패키지**: `node_modules` 안의 `.wm-lock-sha256` 표식 파일이 `package-lock.json`의 SHA-256과 다르거나 없으면 `npm ci`를 하고 성공 뒤 그 파일을 쓴다. 소스만 바뀌면 `npm ci`는 건너뛴다.
5. **빌드**: `npm run build -- --outDir builds/.next-<지문> --emptyOutDir`(builds 폴더 안의 임시 폴더). `index.html`이 없으면 실패.
6. **게시**: `.next-<지문>`을 `<지문>`으로 이름을 바꾸고(같은 이름이 남아 있으면 먼저 지우되 `current`인 폴더는 덮지 않는다) 기록을 쓴 뒤 `atomic_write(current, 지문)`(`server/world_maker/files.py`)로 가리키는 파일을 바꾼다. 앞 빌드 폴더는 그 뒤에 지운다.
7. **기록**: npm 출력과 실패한 단계를 web 폴더의 `build.log`에 덮어쓴다.

핵심 경계: **내보낼 화면이 바뀌는 순간은 `current` 파일 교체 한 번뿐**이다. 그 앞 어느 단계에서 실패하거나 중단돼도(`KeyboardInterrupt` 포함) `current`는 마지막 성공 빌드를 가리키고 그 폴더는 그대로다. 실패 때는 `.next-<지문>`만 지운다.
교체가 성공한 뒤 옛 폴더를 못 지운 것은 게시 실패가 아니며 다음 시작의 정리 단계가 지운다. 시간 제한은 없어서 npm이 멈추면 서버 시작도 기다린다.

## 서버 쪽 연결

- `server/world_maker/cli.py`의 `cmd_serve`는 `create_app` 전에 `ensure_web_build(cfg.web_dir)`를 부르고 "화면: 빌드함 / 소스가 같아 빌드 건너뜀 / 빌드 실패 — 이유 · 기록: 경로" 한 줄을 출력한 뒤 결과와 관계없이 서버를 띄운다. `Config.web_dir`은 `REPO_ROOT / "web"`(`server/world_maker/config.py`).
- `create_app(world, *, web_build=...)`(`server/world_maker/app.py`): `dist`가 있으면 `/ui`에 그 폴더를, `/`에 그 `index.html`을 내보내고 모든 응답을 `Cache-Control: no-cache`로 둔다(매번 재검증). `web_build`를 주지 않으면(시험 등) "빌드를 실행하지 않았습니다" 실패 상태로 본다.
- `dist`가 없으면 `/`가 오류 한 줄·기록 위치·`cd web && npm ci && npm run build` 안내 HTML(200)을 준다. API는 그대로 동작한다.
- `GET /ui-build`(토큰 필요, 모든 역할)는 `{ok, built, error, log}`(`log`는 파일 내용이 아닌 경로)를 돌려준다. 계약은 `spec/api.md`의 상태 절. 화면은 로그인 뒤 한 번 읽어 `ok`가 false면 위 줄 아래에 "새 화면 빌드 실패 — 마지막으로 성공한 화면입니다. 기록: …" 띠를 보인다([[top-bar-and-work-drawer]]의 `CoreHeader`).

## 시험

`tests/test_web_build.py`가 소스 동일 시 건너뜀, 잠금 파일 변경 시 `npm ci` 선행, 빌드·게시 실패와 중단 때 이전 화면 유지(`GET /ui-build`가 실패를 알림), 중단된 게시의 찌꺼기 정리, 빌드한 적 없을 때의 안내 페이지, 성공할 때만 `current` 교체, `/ui-build`의 토큰 요구를 다룬다. 이 위키를 쓰면서 실행하지는 않았다.
