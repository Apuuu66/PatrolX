/**
 * 告警规则展示辅助：人类可读时长、千分位计数与状态 / 严重级语义色。
 *
 * 只做展示层格式化，不改变契约字段的含义与单位（秒、次、条）。
 */

export interface AlarmLabelMeta {
  label: string;
  /** 填充色：色点、分段条等。 */
  color: string;
  /** 文本安全色：白底上对比度 ≥ 4.5:1。 */
  textColor: string;
}

export const ALARM_SEVERITY_META: Record<string, AlarmLabelMeta> = {
  CRITICAL: { label: "紧急", color: "#ff4d4f", textColor: "#cf1322" },
  HIGH: { label: "严重", color: "#fa541c", textColor: "#a8071a" },
  MEDIUM: { label: "重要", color: "#faad14", textColor: "#874d00" },
  LOW: { label: "次要", color: "#1677ff", textColor: "#0958d9" },
  UNKNOWN: { label: "未知", color: "#8c8c8c", textColor: "#595959" },
  NONE: { label: "无", color: "#52c41a", textColor: "#237804" },
};

export const ALARM_STATUS_META: Record<string, AlarmLabelMeta> = {
  "Not Cleared": { label: "未清除", color: "#ff4d4f", textColor: "#cf1322" },
  "Normal Cleared": { label: "正常清除", color: "#52c41a", textColor: "#237804" },
  "Reset Cleared": { label: "重置清除", color: "#fa8c16", textColor: "#ad4e00" },
  Unknown: { label: "未知", color: "#8c8c8c", textColor: "#595959" },
};

/** 严重级展示顺序：紧急 → 严重 → 重要 → 次要 → 未知。 */
export const ALARM_SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"] as const;

/** 状态展示顺序：未清除 → 正常清除 → 重置清除 → 未知。 */
export const ALARM_STATUS_ORDER = ["Not Cleared", "Normal Cleared", "Reset Cleared", "Unknown"] as const;

const INTEGER_FORMAT = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });

/** 计数千分位；空值返回占位符，不把缺失伪装成 0。 */
export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return INTEGER_FORMAT.format(value);
}

/**
 * 秒 → 人类可读时长，优先使用较大的整数单位：
 * 59 秒以内显示秒，1 小时以内显示分钟，1 天以内显示小时，以上显示天。
 * 空值返回占位符。
 */
export function formatDurationSec(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  if (value < 60) return `${Math.round(value)} 秒`;
  if (value < 3600) return `${Math.round(value / 60)} 分钟`;
  if (value < 86400) return `${(value / 3600).toFixed(1)} 小时`;
  return `${(value / 86400).toFixed(1)} 天`;
}

/** 时长的完整秒数，用作 Tooltip，保留原始精度。 */
export function durationTitle(value: number | null | undefined): string | undefined {
  if (value === null || value === undefined || !Number.isFinite(value)) return undefined;
  return `${formatCount(value)} 秒`;
}
