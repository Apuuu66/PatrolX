import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  AlarmRuleOverview,
} from "./AlarmRuleOverview";
import type { AlarmActiveMetadata } from "./AlarmActiveStatePanel";
import type { AlarmRecurrenceMetadata } from "./AlarmRecurrencePanel";

const flags = {
  multi_lifecycle: true,
  repeat_reporting: true,
  short_alarm: false,
  rapid_recurrence: true,
  reset_cleared: false,
};

const recurrence: AlarmRecurrenceMetadata = {
  schema_version: 2,
  window: {
    lookback_days: 90,
    basis: "coverage_end",
    start_at: "2026-08-02T17:32:53+00:00",
    end_at: "2026-10-31T17:32:53+00:00",
    included_records: 2209,
    excluded_records: 0,
  },
  coverage: {
    start_at: "2026-10-31T09:00:01+00:00",
    end_at: "2026-10-31T17:32:53+00:00",
    end_basis: "max_valid_alarm_timestamp",
  },
  totals: {
    valid_records: 2209,
    alarm_types: 44,
    repeat_reporting_types: 19,
    rapid_recurrence_types: 26,
    window_excluded_records: 0,
    estimated_report_totals_complete: true,
  },
  status_counts: {
    "Not Cleared": 16,
    "Normal Cleared": 2179,
    "Reset Cleared": 14,
    Unknown: 0,
  },
  severity_counts: { CRITICAL: 79, HIGH: 2060, MEDIUM: 0, LOW: 70, UNKNOWN: 0 },
  types: [
    {
      type_key: "type-ntp",
      app_name: "UMF核心服务",
      alarm_id: "031302",
      alarm_name: "Failed to Synchronize Time with the NTP Server",
      object: "umf-1",
      lifecycle_count: 1,
      not_cleared_count: 1,
      raw_repeat_times_total: 41695,
      max_single_repeat_times: 41695,
      estimated_report_total: 41696,
      repeat_totals_complete: true,
      first_raised_at: "2026-10-31T09:00:01+00:00",
      last_raised_at: "2026-10-31T17:00:01+00:00",
      max_duration_sec: 1_965_833,
      min_adjacent_gap_sec: 60,
      status_counts: { "Not Cleared": 1, "Normal Cleared": 0, "Reset Cleared": 0, Unknown: 0 },
      severity_counts: { CRITICAL: 1, HIGH: 0, MEDIUM: 0, LOW: 0, UNKNOWN: 0 },
      flags,
      object_count: 1,
      source_refs: [{ source_file: "alarm/history.csv", line_no: 2 }],
    },
  ],
  notes: [],
};

const active: AlarmActiveMetadata = {
  schema_version: 1,
  coverage: {
    start_at: "2026-10-31T09:00:01+00:00",
    end_at: "2026-10-31T17:32:53+00:00",
    end_basis: "max_valid_alarm_timestamp",
    observation_note: "coverage_end 是告警数据末刻",
  },
  totals: {
    valid_records: 2209,
    active_records: 16,
    active_groups: 11,
    details_truncated: false,
    findings_truncated: false,
  },
  active_severity_counts: { CRITICAL: 1, HIGH: 11, MEDIUM: 0, LOW: 4, UNKNOWN: 0 },
  groups: [
    {
      group_key: "group-1",
      app_name: "UMF核心服务",
      alarm_id: "031302",
      alarm_name: "NTP 同步失败",
      object: "umf-1",
      severity: "CRITICAL",
      first_raised_at: "2026-10-30T09:00:01+00:00",
      last_raised_at: "2026-10-31T17:00:01+00:00",
      duration_sec: 172_800,
      lifecycle_count: 2,
      raw_repeat_times_total: 3,
      max_single_repeat_times: 2,
      estimated_report_total: 4,
      repeat_totals_complete: true,
      source_refs: [{ source_file: "alarm/history.csv", line_no: 2 }],
    },
    {
      group_key: "group-2",
      app_name: "UMF核心服务",
      alarm_id: "100201",
      alarm_name: "服务不可用",
      object: "umf-2",
      severity: "HIGH",
      first_raised_at: "2026-10-31T14:00:01+00:00",
      last_raised_at: "2026-10-31T17:00:01+00:00",
      duration_sec: 10_800,
      lifecycle_count: 1,
      raw_repeat_times_total: 1,
      max_single_repeat_times: 1,
      estimated_report_total: 2,
      repeat_totals_complete: true,
      source_refs: [{ source_file: "alarm/history.csv", line_no: 9 }],
    },
    ...["umf-pod-0", "umf-pod-1", "umf-pod-2"].map((object, index) => ({
      group_key: `security-${index}`,
      app_name: "UMF核心服务",
      alarm_id: `8552${index}`,
      alarm_name: "No Certificate Is Configured",
      object,
      severity: "HIGH",
      first_raised_at: "2026-10-08T17:27:24+00:00",
      last_raised_at: "2026-10-08T17:27:24+00:00",
      duration_sec: 1_957_679,
      lifecycle_count: 1,
      raw_repeat_times_total: 7,
      max_single_repeat_times: 7,
      estimated_report_total: 8,
      repeat_totals_complete: true,
      source_refs: [{ source_file: "alarm/history.csv", line_no: 100 + index }],
    })),
  ],
  records: [],
  notes: [],
};

describe("AlarmRuleOverview", () => {
  it("反复上报规则首屏给出结论、关键数字和以数据末刻为基的窗口口径", () => {
    render(<AlarmRuleOverview alarmRecurrence={recurrence} fallbackConclusion="fallback" />);

    const overview = screen.getByTestId("alarm-rule-overview").textContent ?? "";
    expect(overview).toContain("反复上报高度集中");
    expect(overview).toContain("Failed to Synchronize Time with the NTP Server");
    expect(overview).toContain("41,696 次");
    expect(overview).toContain("22.8 天");
    expect(screen.getByTestId("alarm-recurrence-priority").textContent).toContain("P0");
    expect(screen.getByTestId("alarm-recurrence-concentration").textContent).toContain("上报量集中度");
    expect(overview).toContain("统计窗口");
    expect(overview).toContain("近 90 天");
    expect(overview).toContain("以数据末刻为基");
    expect(overview).toContain("窗口外");
    expect(overview).toContain("未清除16");
    expect(overview).toContain("严重2,060");
  });

  it("未清除规则首屏给出实时结论，并明确不受统计窗口约束", () => {
    render(<AlarmRuleOverview alarmActive={active} fallbackConclusion="fallback" />);

    const overview = screen.getByTestId("alarm-rule-overview").textContent ?? "";
    expect(overview).toContain("仍有 16 条告警未清除（11 组）");
    expect(overview).toContain("最长持续");
    expect(screen.getByTestId("alarm-active-clusters").textContent).toContain("证书 / 安全配置未恢复");
    expect(screen.getByTestId("alarm-active-clusters").textContent).toContain("P0 · 集中爆发");
    expect(screen.getByTestId("alarm-active-severity").textContent).toContain("紧急 CRITICAL");
    expect(overview).toContain("观察末刻");
    expect(overview).toContain("不受统计窗口约束");
    expect(overview).toContain("按数据末刻实时判定");
    expect(overview).toContain("紧急1");
    expect(overview).toContain("严重11");
  });
});
