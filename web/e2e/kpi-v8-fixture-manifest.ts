/**
 * KPI v8 E2E fixture manifest 契约。
 *
 * manifest 只保存从真实上传任务发布产物派生的任务身份、包指纹、稳定计数和
 * 一个可用于基线建议的指标样本；不得预固定运行期生成的 result/evidence ID。
 */

export const FIXTURE_MANIFEST_SCHEMA_VERSION = "patrolx.kpi-v8-e2e-fixture-manifest/1";

export interface KpiV8FixtureCounts {
  units_total: number;
  metrics_total: number;
  metric_results_total: number;
  needs_attention_total: number;
  no_data_total: number;
  conflict_total: number;
  ignored_columns_total: number;
  pending_total: number;
}

export interface KpiV8FixtureMetric {
  unit_id: string;
  source_column_key: string;
  object_key: string;
}

export interface KpiV8FixtureTask {
  task_id: string;
  package_file: string;
  package_sha256: string;
  expected_counts: KpiV8FixtureCounts;
  metric_sample: KpiV8FixtureMetric;
}

export interface KpiV8FixtureManifest {
  schema_version: string;
  evidence_root: string;
  tasks: {
    a: KpiV8FixtureTask;
    b: KpiV8FixtureTask;
    cleaned: KpiV8FixtureTask;
  };
}

const REQUIRED_COUNT_FIELDS = [
  "units_total",
  "metrics_total",
  "metric_results_total",
  "needs_attention_total",
  "no_data_total",
  "conflict_total",
  "ignored_columns_total",
  "pending_total",
] as const;

const TASK_KEYS = ["a", "b", "cleaned"] as const;
type TaskKey = (typeof TASK_KEYS)[number];

function assertRecord(value: unknown, field: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${field} 必须是对象`);
  }
  return value as Record<string, unknown>;
}

function assertText(value: unknown, field: string): string {
  if (typeof value !== "string" || !value) {
    throw new Error(`${field} 必须是非空字符串`);
  }
  return value;
}

function assertCounts(value: unknown, field: string): KpiV8FixtureCounts {
  const record = assertRecord(value, field);
  const result = {} as Record<(typeof REQUIRED_COUNT_FIELDS)[number], number>;
  for (const key of REQUIRED_COUNT_FIELDS) {
    const item = record[key];
    if (!Number.isInteger(item) || (item as number) < 0) {
      throw new Error(`${field}.${key} 必须是非负整数`);
    }
    result[key] = item as number;
  }
  return result;
}

function assertMetric(value: unknown, field: string): KpiV8FixtureMetric {
  const record = assertRecord(value, field);
  return {
    unit_id: assertText(record.unit_id, `${field}.unit_id`),
    source_column_key: assertText(record.source_column_key, `${field}.source_column_key`),
    object_key: assertText(record.object_key, `${field}.object_key`),
  };
}

function assertTask(value: unknown, field: string): KpiV8FixtureTask {
  const record = assertRecord(value, field);
  return {
    task_id: assertText(record.task_id, `${field}.task_id`),
    package_file: assertText(record.package_file, `${field}.package_file`),
    package_sha256: assertText(record.package_sha256, `${field}.package_sha256`),
    expected_counts: assertCounts(record.expected_counts, `${field}.expected_counts`),
    metric_sample: assertMetric(record.metric_sample, `${field}.metric_sample`),
  };
}

/** 结构校验不复制 JSON Schema；这里只看护下游 E2E 依赖的必需字段。 */
export function validateKpiV8FixtureManifest(value: unknown): asserts value is KpiV8FixtureManifest {
  const manifest = assertRecord(value, "manifest");
  if (manifest.schema_version !== FIXTURE_MANIFEST_SCHEMA_VERSION) {
    throw new Error("manifest.schema_version 不受支持");
  }
  assertText(manifest.evidence_root, "manifest.evidence_root");
  const tasks = assertRecord(manifest.tasks, "manifest.tasks");
  for (const key of TASK_KEYS) {
    assertTask(tasks[key], `manifest.tasks.${key}`);
  }
}
