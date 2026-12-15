const CATEGORY_LABELS: Record<string, string> = {
  log: "日志",
  kpi: "KPI",
  alarm: "告警",
  config: "配置",
  other: "其他",
};

export function getRuleCategoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category;
}

export function getRuleCategoryOptionsText(category: string, count: number): string {
  return `${getRuleCategoryLabel(category)} ${count}`;
}
