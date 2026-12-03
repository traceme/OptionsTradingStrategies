#!/usr/bin/env bash
# run_all_verify.sh — 统一核查入口（OPT-05，2026-09-28）
#
# 顺序：verify_inputs（CURRENT 指定的冻结清单无漂移，失败即停）→ verify_inputs_baseline（切换前清单只差预期的两个文件）→ 7 个阶段核查 → 附加核查 → verify_doc_numbers（文档数字对账）。
# 只读：不运行任何采集、下载或会改写 v4 证据的脚本（01–04、build_iv_master、snapshot_option_chains、各阶段主脚本）。
# 各 verify 只重写自己的核查记录（V_status_*.json、spotchecks、F_verify_report 等）；verify_write_guard 在前后比对
# research/ 与 data/，其余文件有任何改动都判失败。
#
# 用法（任意目录）：bash src/run_all_verify.sh            # 全部
#                   bash src/run_all_verify.sh --quick    # 跳过耗时约 3 分钟的 verify_tests
# 退出码：0 全部通过；1 有核查失败；2 冻结输入漂移（其余未运行）。
# 汇总：research/logs/run_all_verify_<时间>/summary.json 与各步日志。
set -u
cd "$(dirname "$0")/.."
PY="${PY:-/Library/Frameworks/Python.framework/Versions/3.12/bin/python3}"
QUICK=0
[ "${1:-}" = "--quick" ] && QUICK=1
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="research/logs/run_all_verify_${STAMP}"
mkdir -p "$LOG"
SNAP="$LOG/write_guard_before.json"
"$PY" src/verify_write_guard.py snapshot "$SNAP"

names=(); codes=(); secs=()
run() {  # run <名字> <命令...>
  local name="$1"; shift
  local t0=$SECONDS
  "$@" > "$LOG/$name.log" 2>&1
  local rc=$?
  names+=("$name"); codes+=("$rc"); secs+=("$((SECONDS - t0))")
  printf '%-28s rc=%-3s %4ss  %s\n' "$name" "$rc" "$((SECONDS - t0))" "$(tail -n 1 "$LOG/$name.log" | cut -c1-110)"
  return $rc
}

echo "== run_all_verify ${STAMP}（日志 ${LOG}）"
run verify_inputs "$PY" -W ignore src/verify_inputs.py --json research/manifests/V_status_verify_inputs.json
if [ "${codes[0]}" != "0" ]; then
  echo "冻结输入不一致（verify_inputs rc=${codes[0]}），后续核查不运行。"
  exit 2
fi

# 切换前基线（v5-baseline）的清单：2026-09-28 主表切换为"真实快照优先"后，只允许这两个文件与旧清单不同
run verify_inputs_baseline "$PY" -W ignore src/verify_inputs.py --manifest research/manifests/inputs_2026-09-28.json \
    --expect-drift data/options/iv_history/iv30_daily_master.csv data/options/iv_history/iv30_daily_all_sources.csv \
    --json research/manifests/V_status_verify_inputs_baseline.json

# 7 个阶段核查（均独立重写计算，不 import 被核查的主脚本逻辑，只读输入）
run phaseA_verify            "$PY" -W ignore src/phaseA_verify.py
run phaseA_B2_verify         "$PY" -W ignore src/phaseA_B2_verify.py
run verify_iv_master         "$PY" -W ignore src/data_providers/verify_iv_master.py
run verify_phaseB1           "$PY" -W ignore src/phaseB/verify_phaseB1.py
run verify_seqsim            "$PY" -W ignore src/phaseB2/verify_seqsim.py
if [ "$QUICK" = "0" ]; then
  run verify_tests           "$PY" -W ignore src/phaseB2/verify_tests.py
else
  echo "verify_tests                 跳过（--quick）"
fi
run verify_strategy_evidence "$PY" -W ignore src/strategy/verify_strategy_evidence.py

# 附加核查（v5 各任务的专项核对；只读）
run phaseA_B_censoring_check "$PY" -W ignore src/phaseA_B_censoring_check.py
run verify_e_report_numbers  "$PY" -W ignore src/valuation/verify_e_report_numbers.py
run verify_v5_doc_edits      "$PY" -W ignore src/strategy/verify_v5_doc_edits.py
run verify_sources           "$PY" -W ignore src/sources/build_source_index.py
run no_absolute_paths        bash -c '! grep -rln --include="*.py" --include="*.sh" "/Users/mac/projects/Investment""Around/OptionsTradingStrategies" src && echo "src/ 下没有写死的项目绝对路径"'

# 文档数字对账（最后运行：依赖上面各阶段 CSV 都已核对）
run verify_doc_numbers       "$PY" -W ignore src/strategy/verify_doc_numbers.py
run verify_cc_doc            "$PY" -W ignore src/cc_overvalued/verify_cc_doc.py
run verify_cc14_doc          "$PY" -W ignore src/cc14/verify_cc14_doc.py
run verify_rich_doc          "$PY" -W ignore src/cc14/rich/verify_rich_doc.py
run verify_sell_doc          "$PY" -W ignore src/cc14/sell/verify_sell_doc.py
run verify_current_week      "$PY" -I -W ignore src/cc14/sell/current_week_verify.py
run verify_neocloud          "$PY" -I -W ignore src/valuation/neocloud/verify.py
run verify_crwv_alt          "$PY" -I -W ignore src/valuation/crwv_alt/verify.py
# 已封存的 11-13 专项：只在临时项目视图重放原核查；不得读 current 输入/源码或写回历史记录。
run verify_six_review        "$PY" -I -W ignore src/cc14/sell/archive_week.py verify --asof 2026-11-13 --check six_review
run verify_revision_card     "$PY" -I -W ignore src/cc14/sell/archive_week.py verify --asof 2026-11-13 --check revision_card
run verify_classic_card      "$PY" -I -W ignore src/cc14/sell/archive_week.py verify --asof 2026-11-13 --check classic_card
run verify_card_methods      "$PY" -I -W ignore src/cc14/sell/archive_week.py verify --asof 2026-11-13 --check card_methods
run verify_six_weekly        "$PY" -I -W ignore src/valuation/six_weekly/verify.py --asof 2026-11-20
run verify_weekly_card       "$PY" -I -W ignore src/cc14/sell/verify_weekly_card.py
run verify_reassessment      "$PY" -I -W ignore src/valuation/reassessment/verify.py
run verify_reassessed_card    "$PY" -I -W ignore src/cc14/sell/verify_reassessed_card.py

run write_guard              "$PY" src/verify_write_guard.py compare "$SNAP" --json "$LOG/write_guard.json"

fail=0
{
  echo "{\"stamp\": \"$STAMP\", \"quick\": $QUICK, \"steps\": ["
  for i in "${!names[@]}"; do
    [ "${codes[$i]}" != "0" ] && fail=1
    sep=","; [ "$i" = "$((${#names[@]} - 1))" ] && sep=""
    echo "  {\"name\": \"${names[$i]}\", \"rc\": ${codes[$i]}, \"seconds\": ${secs[$i]}}$sep"
  done
  echo "], \"status\": \"$([ $fail = 0 ] && echo passed || echo failed)\"}"
} > "${LOG}/summary.json"
echo "== $([ $fail = 0 ] && echo 全部通过 || echo 有失败)：${LOG}/summary.json"
exit $fail
