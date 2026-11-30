/**
 * v7 E2E fixture manifest 契约。
 *
 * T004A1 固定任务 ID、generation 时间和配置实体 ID；result/evidence ID 禁止预固定，
 * 必须由 T004A2 从真实发布产物的 current.json / manifest.json / API 派生后再写入。
 */

export const FIXTURE_MANIFEST_SCHEMA_VERSION = "patrolx.kpi-v7-e2e-fixture-manifest/1";

const TASK_ID_PATTERN = "^task-[A-Za-z0-9_.-]+$";
const GENERATION_ID_PATTERN = "^g_[0-9]{8}T[0-9]{6}Z_[0-9a-f]{12}$";
const RESULT_ID_PATTERN = "^kr_[0-9a-f]{32}$";
const EVIDENCE_ID_PATTERN = "^ev_[0-9a-f]{32}$";
const SHA256_PATTERN = "^[0-9a-f]{64}$";

export const fixtureManifestSchema = {
  $schema: "https://json-schema.org/draft/2020-12/schema",
  $id: "patrolx.kpi-v7-e2e-fixture-manifest.schema.json",
  title: "PatrolX KPI v7 E2E fixture manifest",
  type: "object",
  additionalProperties: false,
  required: ["schema_version", "evidence_root", "derivation", "tasks"],
  properties: {
    schema_version: { const: FIXTURE_MANIFEST_SCHEMA_VERSION },
    evidence_root: { type: "string", minLength: 1 },
    derivation: {
      type: "object",
      additionalProperties: false,
      required: ["result_ids", "evidence_ids", "baseline_revisions", "config_entity_ids"],
      properties: {
        result_ids: { type: "string", minLength: 1 },
        evidence_ids: { type: "string", minLength: 1 },
        baseline_revisions: { type: "string", minLength: 1 },
        config_entity_ids: { type: "string", minLength: 1 },
      },
    },
    tasks: {
      type: "object",
      additionalProperties: false,
      required: ["a", "b", "cleaned"],
      properties: {
        a: { $ref: "#/$defs/task" },
        b: { $ref: "#/$defs/task" },
        cleaned: { $ref: "#/$defs/task" },
      },
    },
  },
  $defs: {
    task: {
      type: "object",
      additionalProperties: false,
      required: [
        "task_id",
        "package_file",
        "package_sha256",
        "generation_id",
        "result_ids",
        "evidence_ids",
        "damaged_evidence_ids",
        "expected_counts",
        "baseline_revisions",
        "config_entity_ids",
      ],
      properties: {
        task_id: { type: "string", pattern: TASK_ID_PATTERN },
        package_file: { type: "string", minLength: 1 },
        package_sha256: { type: "string", pattern: SHA256_PATTERN },
        generation_id: { type: "string", pattern: GENERATION_ID_PATTERN },
        result_ids: {
          type: "array",
          items: { type: "string", pattern: RESULT_ID_PATTERN },
          uniqueItems: true,
        },
        evidence_ids: {
          type: "array",
          items: { type: "string", pattern: EVIDENCE_ID_PATTERN },
          uniqueItems: true,
        },
        damaged_evidence_ids: {
          type: "array",
          items: { type: "string", pattern: EVIDENCE_ID_PATTERN },
          uniqueItems: true,
        },
        expected_counts: {
          type: "object",
          additionalProperties: false,
          required: ["total", "needs_attention", "team_focus", "no_baseline", "unjudgeable"],
          properties: {
            total: { type: "integer", minimum: 0 },
            needs_attention: { type: "integer", minimum: 0 },
            team_focus: { type: "integer", minimum: 0 },
            no_baseline: { type: "integer", minimum: 0 },
            unjudgeable: { type: "integer", minimum: 0 },
          },
        },
        baseline_revisions: {
          type: "object",
          additionalProperties: { type: "string", minLength: 1 },
        },
        config_entity_ids: {
          type: "object",
          additionalProperties: { type: "string", minLength: 1 },
        },
      },
    },
  },
} as const;

export interface ExpectedCounts {
  total: number;
  needs_attention: number;
  team_focus: number;
  no_baseline: number;
  unjudgeable: number;
}

export interface PublicationSnapshot {
  taskId: string;
  generationId: string;
  resultIds: string[];
  evidenceIds: string[];
  damagedEvidenceIds: string[];
  expectedCounts: ExpectedCounts;
  baselineRevisions: Record<string, string>;
  configEntityIds: Record<string, string>;
}

export interface FixtureManifestSnapshots {
  a: PublicationSnapshot;
  b: PublicationSnapshot;
  cleaned: PublicationSnapshot;
}

export class FixtureManifestError extends Error {}

type UnknownRecord = Record<string, unknown>;

const TASK_KEYS = ["a", "b", "cleaned"] as const;
type TaskKey = (typeof TASK_KEYS)[number];

const COUNT_KEYS = ["total", "needs_attention", "team_focus", "no_baseline", "unjudgeable"] as const;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function assertString(value: unknown, field: string, pattern: RegExp): string {
  if (typeof value !== "string" || !pattern.test(value)) {
    throw new FixtureManifestError(`${field} 格式无效`);
  }
  return value;
}

function assertStringArray(
  value: unknown,
  field: string,
  pattern: RegExp,
): string[] {
  if (!Array.isArray(value)) {
    throw new FixtureManifestError(`${field} 必须是数组`);
  }
  const values = value.map((item) => assertString(item, field, pattern));
  if (new Set(values).size !== values.length) {
    throw new FixtureManifestError(`${field} 不得包含重复项`);
  }
  return values;
}

function assertStringMap(value: unknown, field: string): Record<string, string> {
  if (!isRecord(value)) {
    throw new FixtureManifestError(`${field} 必须是对象`);
  }
  const result: Record<string, string> = {};
  for (const [key, item] of Object.entries(value)) {
    if (!key || typeof item !== "string" || !item) {
      throw new FixtureManifestError(`${field}.${key} 必须是非空字符串`);
    }
    result[key] = item;
  }
  return result;
}

function assertCounts(value: unknown, field: string): ExpectedCounts {
  if (!isRecord(value)) {
    throw new FixtureManifestError(`${field} 必须是对象`);
  }
  for (const key of COUNT_KEYS) {
    if (!(key in value)) {
      throw new FixtureManifestError(`${field} 缺少必需字段 ${key}`);
    }
    const count = value[key];
    if (!Number.isInteger(count) || (count as number) < 0) {
      throw new FixtureManifestError(`${field}.${key} 必须是非负整数`);
    }
  }
  for (const key of Object.keys(value)) {
    if (!COUNT_KEYS.includes(key as (typeof COUNT_KEYS)[number])) {
      throw new FixtureManifestError(`${field} 包含未知字段 ${key}`);
    }
  }
  return value as unknown as ExpectedCounts;
}

function sorted(values: readonly string[]): string[] {
  return [...values].sort();
}

function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(",")}]`;
  }
  if (isRecord(value)) {
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

function assertTask(
  value: unknown,
  key: TaskKey,
  snapshot: PublicationSnapshot,
): void {
  const prefix = `tasks.${key}`;
  if (!isRecord(value)) {
    throw new FixtureManifestError(`${prefix} 必须是对象`);
  }
  const required = [
    "task_id",
    "package_file",
    "package_sha256",
    "generation_id",
    "result_ids",
    "evidence_ids",
    "damaged_evidence_ids",
    "expected_counts",
    "baseline_revisions",
    "config_entity_ids",
  ];
  for (const field of required) {
    if (!(field in value)) {
      throw new FixtureManifestError(`${prefix} 缺少必需字段 ${field}`);
    }
  }
  for (const field of Object.keys(value)) {
    if (!required.includes(field)) {
      throw new FixtureManifestError(`${prefix} 包含未知字段 ${field}`);
    }
  }

  const taskId = assertString(value.task_id, `${prefix}.task_id`, new RegExp(TASK_ID_PATTERN));
  const packageFile = assertString(value.package_file, `${prefix}.package_file`, /^.+$/);
  assertString(value.package_sha256, `${prefix}.package_sha256`, new RegExp(SHA256_PATTERN));
  const generationId = assertString(
    value.generation_id,
    `${prefix}.generation_id`,
    new RegExp(GENERATION_ID_PATTERN),
  );
  const resultIds = assertStringArray(value.result_ids, `${prefix}.result_ids`, new RegExp(RESULT_ID_PATTERN));
  const evidenceIds = assertStringArray(value.evidence_ids, `${prefix}.evidence_ids`, new RegExp(EVIDENCE_ID_PATTERN));
  const damagedEvidenceIds = assertStringArray(
    value.damaged_evidence_ids,
    `${prefix}.damaged_evidence_ids`,
    new RegExp(EVIDENCE_ID_PATTERN),
  );
  const expectedCounts = assertCounts(value.expected_counts, `${prefix}.expected_counts`);
  const baselineRevisions = assertStringMap(value.baseline_revisions, `${prefix}.baseline_revisions`);
  const configEntityIds = assertStringMap(value.config_entity_ids, `${prefix}.config_entity_ids`);

  if (taskId !== snapshot.taskId) {
    throw new FixtureManifestError(`${prefix}.task_id 与发布快照不一致`);
  }
  if (generationId !== snapshot.generationId) {
    throw new FixtureManifestError(`${prefix}.generation_id 与发布快照不一致`);
  }
  if (canonicalJson(sorted(resultIds)) !== canonicalJson(sorted(snapshot.resultIds))) {
    throw new FixtureManifestError(`${prefix}.result_ids 与发布快照不一致`);
  }
  if (canonicalJson(sorted(evidenceIds)) !== canonicalJson(sorted(snapshot.evidenceIds))) {
    throw new FixtureManifestError(`${prefix}.evidence_ids 与发布快照不一致`);
  }
  if (canonicalJson(sorted(damagedEvidenceIds)) !== canonicalJson(sorted(snapshot.damagedEvidenceIds))) {
    throw new FixtureManifestError(`${prefix}.damaged_evidence_ids 与发布快照不一致`);
  }
  if (canonicalJson(expectedCounts) !== canonicalJson(snapshot.expectedCounts)) {
    throw new FixtureManifestError(`${prefix}.expected_counts 与发布快照不一致`);
  }
  if (canonicalJson(baselineRevisions) !== canonicalJson(snapshot.baselineRevisions)) {
    throw new FixtureManifestError(`${prefix}.baseline_revisions 与发布快照不一致`);
  }
  if (canonicalJson(configEntityIds) !== canonicalJson(snapshot.configEntityIds)) {
    throw new FixtureManifestError(`${prefix}.config_entity_ids 与发布快照不一致`);
  }
  if (!packageFile) {
    throw new FixtureManifestError(`${prefix}.package_file 不能为空`);
  }
}

/**
 * 校验 manifest 结构，并逐字段比对真实发布快照。
 * 任何 result/evidence ID 与派生快照不一致都 fail-closed。
 */
export function validateFixtureManifest(
  manifest: unknown,
  snapshots: FixtureManifestSnapshots,
): void {
  if (!isRecord(manifest)) {
    throw new FixtureManifestError("fixture manifest 必须是对象");
  }
  if (manifest.schema_version !== FIXTURE_MANIFEST_SCHEMA_VERSION) {
    throw new FixtureManifestError("schema_version 不受支持");
  }
  if (typeof manifest.evidence_root !== "string" || !manifest.evidence_root) {
    throw new FixtureManifestError("evidence_root 必须是非空字符串");
  }
  if (!isRecord(manifest.derivation)) {
    throw new FixtureManifestError("derivation 必须是对象");
  }
  for (const field of ["result_ids", "evidence_ids", "baseline_revisions", "config_entity_ids"]) {
    if (typeof manifest.derivation[field] !== "string" || !manifest.derivation[field]) {
      throw new FixtureManifestError(`derivation.${field} 必须是非空字符串`);
    }
  }
  for (const field of Object.keys(manifest.derivation)) {
    if (!["result_ids", "evidence_ids", "baseline_revisions", "config_entity_ids"].includes(field)) {
      throw new FixtureManifestError(`derivation 包含未知字段 ${field}`);
    }
  }

  if (!isRecord(manifest.tasks)) {
    throw new FixtureManifestError("tasks 必须是对象");
  }
  for (const key of Object.keys(manifest.tasks)) {
    if (!TASK_KEYS.includes(key as TaskKey)) {
      throw new FixtureManifestError(`tasks 包含未知任务 ${key}`);
    }
  }
  for (const key of TASK_KEYS) {
    if (!(key in manifest.tasks)) {
      throw new FixtureManifestError(`tasks 缺少必需任务 ${key}`);
    }
    assertTask(manifest.tasks[key], key, snapshots[key]);
  }
}

/** 从 current.json 派生 generation ID。 */
export function deriveGenerationId(current: unknown): string {
  if (!isRecord(current)) {
    throw new FixtureManifestError("current.json 必须是对象");
  }
  const value = current.generation_id;
  if (typeof value !== "string" || !new RegExp(GENERATION_ID_PATTERN).test(value)) {
    throw new FixtureManifestError("current.json 缺少有效 generation_id");
  }
  return value;
}

/** 从发布 manifest.json 的 files 数组中派生 evidence ID。 */
export function deriveEvidenceIds(manifest: unknown): string[] {
  if (!isRecord(manifest) || !Array.isArray(manifest.files)) {
    throw new FixtureManifestError("manifest.json 缺少 files 数组");
  }
  const evidencePattern = /^evidence\/(ev_[0-9a-f]{32})\.json$/;
  const ids = new Set<string>();
  for (const file of manifest.files) {
    if (!isRecord(file) || typeof file.path !== "string") {
      throw new FixtureManifestError("manifest.json files 条目缺少 path");
    }
    const match = evidencePattern.exec(file.path);
    if (match?.[1]) {
      ids.add(match[1]);
    }
  }
  return [...ids].sort();
}

const INDEX_SHARD_PATH_PATTERN = /^result-index\/shard-[0-9a-f]{4}\.json$/;
const RESULT_INDEX_SCHEMA_VERSION = "patrolx.kpi.result-index/1";

/**
 * 从 result.json 的 views.all.index_shards 描述符与已读取的分片内容派生 result ID。
 *
 * 描述符与分片一一对应；任一 entry_count、view、shard_kind、schema_version 或总数
 * 不一致都 fail-closed，避免把预固定或截断的 ID 写进 fixture manifest。
 */
export function deriveResultIds(result: unknown, indexShards: readonly unknown[]): string[] {
  if (!isRecord(result) || !isRecord(result.views) || !isRecord(result.views.all)) {
    throw new FixtureManifestError("result.json 缺少 views.all");
  }
  const all = result.views.all;
  if (!Array.isArray(all.index_shards)) {
    throw new FixtureManifestError("result.json 缺少 views.all.index_shards 数组");
  }
  if (!Array.isArray(indexShards)) {
    throw new FixtureManifestError("result-index 分片列表必须是数组");
  }
  if (indexShards.length !== all.index_shards.length) {
    throw new FixtureManifestError("result-index 分片数量与描述符不一致");
  }
  if (!Number.isInteger(all.total) || (all.total as number) < 0) {
    throw new FixtureManifestError("result.json views.all.total 无效");
  }

  const ids = new Set<string>();
  const seenPaths = new Set<string>();
  all.index_shards.forEach((descriptor, index) => {
    if (!isRecord(descriptor)) {
      throw new FixtureManifestError("views.all.index_shards 条目必须是对象");
    }
    if (typeof descriptor.path !== "string" || !INDEX_SHARD_PATH_PATTERN.test(descriptor.path)) {
      throw new FixtureManifestError("views.all.index_shards 条目 path 无效");
    }
    if (seenPaths.has(descriptor.path)) {
      throw new FixtureManifestError(`views.all.index_shards 包含重复分片 ${descriptor.path}`);
    }
    seenPaths.add(descriptor.path);
    // 发布产物的 views.all 描述符只带 shard_kind=view；view 由所在视图与分片内容共同确认。
    if (descriptor.shard_kind !== "view" || (descriptor.view !== undefined && descriptor.view !== "all")) {
      throw new FixtureManifestError("views.all.index_shards 条目必须是 all 视图分片");
    }
    if (!Number.isInteger(descriptor.entry_count) || (descriptor.entry_count as number) < 0) {
      throw new FixtureManifestError("views.all.index_shards 条目 entry_count 无效");
    }

    const shard = indexShards[index];
    if (!isRecord(shard)) {
      throw new FixtureManifestError(`result-index 分片 ${descriptor.path} 必须是对象`);
    }
    if (shard.schema_version !== RESULT_INDEX_SCHEMA_VERSION) {
      throw new FixtureManifestError(`result-index 分片 ${descriptor.path} schema_version 不受支持`);
    }
    if (shard.shard_kind !== "view" || shard.view !== "all") {
      throw new FixtureManifestError(`result-index 分片 ${descriptor.path} 不是 all 视图分片`);
    }
    if (!Array.isArray(shard.entries)) {
      throw new FixtureManifestError(`result-index 分片 ${descriptor.path} 缺少 entries 数组`);
    }
    if (shard.entries.length !== descriptor.entry_count) {
      throw new FixtureManifestError(`result-index 分片 ${descriptor.path} entries 与 entry_count 不一致`);
    }
    for (const entry of shard.entries) {
      if (!isRecord(entry)) {
        throw new FixtureManifestError(`result-index 分片 ${descriptor.path} entry 必须是对象`);
      }
      const resultId = assertString(
        entry.result_id,
        `result-index 分片 ${descriptor.path} entry.result_id`,
        new RegExp(RESULT_ID_PATTERN),
      );
      if (ids.has(resultId)) {
        throw new FixtureManifestError(`result-index 包含重复 result_id ${resultId}`);
      }
      ids.add(resultId);
    }
  });

  if (ids.size !== all.total) {
    throw new FixtureManifestError(
      `result-index result_id 总数 ${ids.size} 与 views.all.total ${all.total} 不一致`,
    );
  }
  return [...ids].sort();
}
