#!/usr/bin/env bash
# cc14-sell 周度刷新：按 src/cc14/sell/data.py 的 WEEKS 最后一个日期（本期收盘日）重跑全部阶段。
# 用户 2026-10-10：每周按最新数据更新估值与备兑期权卖出方案，呈现与上一期相同（方案文档 + 行动卡）。
#
# 用法（项目根目录）：
#   bash src/cc14/sell/run_week.sh fetch   # 联网抓取（价格、事件、SEC、yfinance、^TNX、复核存档）；链另用 fetch_chains.py 在美东开盘前抓
#   bash src/cc14/sell/run_week.sh build   # 优先已有存档重算；缺 SEC 附件时基本面阶段会取回，非严格离线
# 周度刷新前：把本期日期加到 data.py 的 WEEKS 末尾；上一期的主要结果先存到 research/cc14/sell/archive/<上一期>/（见该目录 README）。
# 一次性研究运行，不是定时任务；不下单。
set -euo pipefail
cd "$(dirname "$0")/../../.."
PY="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -I -W ignore"
mode="${1:-build}"
step() { echo "== $*"; $PY "$@"; }
ASOF="$($PY -c 'import sys;sys.path.insert(0,"src");from cc14.sell.data import ASOF;print(ASOF.date())')"
if [ "$mode" = "finalize" ]; then
  # 六只事实审阅与估值已封存后，只校验和生成最终交付，不重写上游输入。
  step src/valuation/six_weekly/verify.py --asof "$ASOF"
  step src/cc14/sell/weekly_card.py
  step src/cc14/sell/verify_weekly_card.py
  step src/cc14/sell/weekly_report.py
  step src/cc14/sell/doc/build_doc.py
  step src/cc14/sell/verify_sell_doc.py
  step src/cc14/sell/current_week_verify.py
  exit 0
fi
if [ "$mode" != "fetch" ] && [ "$mode" != "build" ] && [ "$mode" != "build-fetch-method" ]; then
  printf '未知模式：%s\n' "$mode" >&2; exit 2
fi
if [ -f "research/valuation/six_weekly_${ASOF}/manifest.json" ]; then
  printf '本期六只估值已封存；请用 finalize 校验并生成最终卡。上游复算须在项目副本中进行。\n' >&2
  exit 3
fi

if [ "$mode" = "fetch" ]; then
  step src/cc14/sell/refresh.py fetch-prices
  step src/cc14/sell/refresh.py fetch-events
  step src/cc14/sell/fundamentals.py --fetch
  step src/cc14/sell/valuation.py --fetch-rate || true     # 先抓 ^TNX；snapshot 未重建时这一步的估值部分会报错，build 时再算
  step src/cc14/sell/recheck/data.py fetch
  step src/cc14/sell/recheck/multiples.py fetch
  step src/cc14/sell/recheck/intrinsic.py fetch
  exit 0
fi

step src/cc14/sell/refresh.py build
step src/cc14/sell/nbis_inputs.py
step src/cc14/sell/fundamentals.py --build
step src/cc14/sell/valuation.py
step src/cc14/sell/options.py
step src/cc14/sell/recheck/data.py build
step src/cc14/sell/recheck/multiples.py build
step src/cc14/sell/recheck/intrinsic.py build
if [ "$mode" = "build-fetch-method" ]; then step src/cc14/sell/recheck/method.py --fetch; else step src/cc14/sell/recheck/method.py; fi
step src/cc14/sell/recheck/synthesis.py
step src/cc14/sell/special_values.py
step src/cc14/sell/user_band.py
step src/cc14/sell/plan.py
step src/cc14/sell/cards.py
step src/cc14/sell/doc/build_doc.py
step src/cc14/sell/weekly_report.py
step src/cc14/sell/verify_sell_doc.py
step src/cc14/sell/current_week_verify.py
