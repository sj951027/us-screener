# 'Commit page data' 스텝의 pull 실패 경로 재현 — 임시 저장소(운영 저장소와 무관)
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
W=$(mktemp -d); cd "$W"; export GIT_CONFIG_GLOBAL="$W/gc"; git config --global user.name t; git config --global user.email t@t; git config --global init.defaultBranch main
git init -q --bare o.git; git clone -q o.git a 2>/dev/null; cd a; mkdir -p docs/data; for f in us_latest.csv us_tilt.csv us_history.json other.csv; do echo 1 > docs/data/$f; done; git add .; git commit -qm i; git push -q origin main; cd ..
step() { sed -n '/^      - name: Commit page data/,/^      # v55/p' "$ROOT"/.github/workflows/collect-data.yml | sed -n '/run: |/,$p' | sed '1d;/^      #/d;s/^          //' > "$W/step.sh"; bash -e "$W/step.sh"; echo "   → 스텝 종료 코드 $?  원격 us_latest=$(git -C "$W/o.git" show main:docs/data/us_latest.csv)"; }
cd a
echo "[1] 원격에 못 닿음(일시 장애 · 토큰 거부) — 충돌이 아님"; echo 2 > docs/data/us_latest.csv; git remote set-url origin "$W/nothere.git"; step
echo "[2] 추적 중인 다른 파일이 바뀌어 있음"; git remote set-url origin "$W/o.git"; git reset -q --hard origin/main; echo 3 > docs/data/us_latest.csv; echo 9 > docs/data/other.csv; step
