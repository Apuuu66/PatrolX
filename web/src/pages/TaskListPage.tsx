import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Flex,
  Form,
  Modal,
  Pagination,
  Popover,
  Segmented,
  Select,
  Space,
  Table,
  Tooltip,
  Typography,
  Upload,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  CaretDownOutlined,
  CaretRightOutlined,
  InfoCircleOutlined,
  PlusOutlined,
  RedoOutlined,
  ReloadOutlined,
} from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import {
  ApiError,
  api,
  type TaskDeleteError,
  type DataPreparation,
  type DictsResponse,
  type OverviewSummary,
  type TaskStatus,
  type TaskSummary,
} from "../api/http";
import {
  categoryLabel,
  formatPreparationIssuePath,
  getPreparationDisplay,
} from "../utils/preparationDisplay";
import { TaskStatusTag } from "../components/StatusBadge";
import { StatusDistribution } from "../components/StatusDistribution";
import { MetadataList } from "../components/MetadataList";
import { usePolling } from "../hooks/usePolling";
import { getTaskDurationDisplay, getTaskMetadataTags } from "../utils/taskCard";
import { getTaskFailureReason, sortTasksForList } from "../utils/taskListSort";
import { sameJsonValue } from "../utils/jsonValue";
import {
  OVERVIEW_METRICS,
  getOverviewDistribution,
  getOverviewMetricValue,
} from "../utils/taskOverview";
import { TABULAR_NUMERIC_CLASS, formatFullTime } from "../utils/timeDisplay";
import { EmptyState, LoadErrorState, PageSkeleton } from "../components/PageState";
import { PageHeader } from "../components/PageHeader";
import { DensitySegmented } from "../components/DensitySegmented";
import { useTableDensity } from "../hooks/useTableDensity";
import {
  deriveTaskIdPreview,
  formatFileSize,
  validatePackageFile,
} from "../utils/uploadPrecheck";

const STATUS_FILTER_OPTIONS = [
  { value: "", label: "全部" },
  { value: "pending", label: "排队中" },
  { value: "running", label: "执行中" },
  { value: "completed", label: "已完成" },
  { value: "failed", label: "失败" },
];

const PREPARATION_STATUS_COLORS: Record<string, string> = {
  pass: "#52c41a",
  warn: "#faad14",
  fail: "#ff4d4f",
  skip: "#1677ff",
  error: "#8c8c8c",
};

function normalizeProductValue(value: unknown): string {
  return typeof value === "string" ? value.trim().toUpperCase() : "";
}

function TaskDeletePanel({
  taskId,
  error,
  retrying,
  onRetry,
}: {
  taskId: string;
  error: TaskDeleteError;
  retrying: boolean;
  onRetry: (taskId: string) => void;
}) {
  return (
    <Alert
      type="error"
      showIcon
      message={
        <Flex align="center" gap={8} wrap="wrap">
          <Typography.Text strong>删除任务失败</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {error.reason}
          </Typography.Text>
        </Flex>
      }
      description={
        <Flex vertical gap={4}>
          <Typography.Text code style={{ fontSize: 12 }}>
            任务 {error.task_id || taskId}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            现场 {error.locations.join("、")}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }} code ellipsis>
            {error.failed_path}
            {error.path_length !== undefined && error.path_limit !== undefined
              ? ` · 长度 ${error.path_length}/${error.path_limit}`
              : ""}
          </Typography.Text>
        </Flex>
      }
      action={
        <Button size="small" icon={<ReloadOutlined />} loading={retrying} onClick={() => onRetry(taskId)}>
          重试删除
        </Button>
      }
    />
  );
}

function PreparationDetails({ preparation }: { preparation: DataPreparation }) {
  const [showAllAbnormal, setShowAllAbnormal] = useState(false);
  const [activeCategories, setActiveCategories] = useState<string[]>([]);
  const display = useMemo(
    () => getPreparationDisplay(preparation, showAllAbnormal),
    [preparation, showAllAbnormal],
  );

  const toggleCategory = (category: string) =>
    setActiveCategories((current) =>
      current.includes(category)
        ? current.filter((value) => value !== category)
        : [...current, category],
    );

  return (
    <div className="preparation-panel">
      <Flex vertical gap={2}>
        <Typography.Text strong>数据准备</Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {display.summary}
        </Typography.Text>
      </Flex>
      <Flex vertical gap={4} style={{ marginTop: 8 }}>
        {display.visibleAbnormalItems.map((item) => {
          const active = activeCategories.includes(item.category);
          const firstIssue = item.issues?.[0];
          return (
            <div key={item.code}>
              <Button
                type="text"
                block
                onClick={() => toggleCategory(item.category)}
                style={{
                  height: "auto",
                  minHeight: 34,
                  justifyContent: "flex-start",
                  paddingInline: 8,
                  textAlign: "left",
                }}
              >
                <Flex align="center" gap={8} style={{ width: "100%" }}>
                  <span
                    aria-hidden
                    style={{
                      width: 8,
                      height: 8,
                      flex: "0 0 auto",
                      borderRadius: "50%",
                      background: PREPARATION_STATUS_COLORS[item.status],
                    }}
                  />
                  <Typography.Text strong style={{ fontSize: 13 }}>
                    {categoryLabel(item.category)}
                    {item.total_count > 0 ? ` ${item.extracted_count}/${item.total_count}` : ""}
                  </Typography.Text>
                  {firstIssue && (
                    <Typography.Text
                      type="secondary"
                      ellipsis
                      style={{ fontSize: 12, flex: 1, minWidth: 0 }}
                    >
                      {firstIssue.reason}
                    </Typography.Text>
                  )}
                  {active ? <CaretDownOutlined /> : <CaretRightOutlined />}
                </Flex>
              </Button>
              {active && (
                <div style={{ padding: "6px 16px 8px" }}>
                  {(item.issues ?? []).map((issue, index) => (
                    <div key={`${issue.type}-${index}`} style={{ marginBottom: 6 }}>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {issue.type} · {issue.reason}
                      </Typography.Text>
                      <Typography.Paragraph style={{ margin: 0, fontSize: 12 }} code ellipsis>
                        {formatPreparationIssuePath(issue)}
                      </Typography.Paragraph>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
        {display.hiddenAbnormalCount > 0 && (
          <Button
            type="link"
            size="small"
            style={{ alignSelf: "flex-start" }}
            onClick={() => setShowAllAbnormal(true)}
          >
            展开全部 {display.abnormalItems.length} 类
          </Button>
        )}
        {display.abnormalItems.length === 0 && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            各分类准备正常或暂无来源数据
          </Typography.Text>
        )}
        {display.normalSummary && (
          <Typography.Text type="secondary" style={{ fontSize: 12, paddingLeft: 8 }}>
            {display.normalSummary}
          </Typography.Text>
        )}
      </Flex>
    </div>
  );
}

/** 探测派生任务 ID 是否已存在；未命中与探测异常都留给创建接口兜底，不阻塞新包上传。 */
async function taskExists(taskId: string): Promise<boolean> {
  try {
    await api.getTask(taskId);
    return true;
  } catch {
    return false;
  }
}

export function TaskListPage() {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const [items, setItems] = useState<TaskSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [status, setStatus] = useState<TaskStatus | "">("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [dicts, setDicts] = useState<DictsResponse | null>(null);
  const [overview, setOverview] = useState<OverviewSummary | null>(null);
  const [form] = Form.useForm();
  const packageKind = Form.useWatch("package_kind", form);
  const isInspection = packageKind !== "log_supplement";
  const [file, setFile] = useState<File | null>(null);
  const [deleteErrors, setDeleteErrors] = useState<Record<string, TaskDeleteError>>({});
  const [rebuildGuidance, setRebuildGuidance] = useState<{
    taskId: string;
    code: string;
    message: string;
  } | null>(null);
  const { density, tableSize, setDensity } = useTableDensity();
  const [deleting, setDeleting] = useState<Record<string, boolean>>({});

  const [uploadConflict, setUploadConflict] = useState<{ taskId: string; message: string } | null>(null);
  const [probedDuplicateId, setProbedDuplicateId] = useState<string | null>(null);

  // 上传前置校验：与后端同规则派生任务 ID，并前移格式 / 空文件 / 超限 / 超长校验（FR-023、R16）。
  const uploadPrecheck = useMemo(() => {
    if (!file) return null;
    const info = { name: file.name, size: file.size };
    return {
      taskId: deriveTaskIdPreview(file.name),
      fileSize: formatFileSize(file.size),
      validation: validatePackageFile(info),
    };
  }, [file]);

  // 当前已加载列表内出现同名任务：提交前给出说明与"查看已有任务"入口（FR-024，不新增接口调用）。
  const uploadDuplicate = useMemo(
    () => (uploadPrecheck ? items.find((item) => item.task_id === uploadPrecheck.taskId) ?? null : null),
    [items, uploadPrecheck],
  );

  // 覆盖确认的唯一目标：列表命中、提交前探测命中或 checksum 冲突提示三者取一（FR-024）。
  const overwriteTargetId = uploadDuplicate?.task_id ?? uploadConflict?.taskId ?? probedDuplicateId;

  const load = useCallback(
    async (background = false) => {
      if (!background) {
        setLoading(true);
        setLoadError(null);
      }
      try {
        const [data, overviewData] = await Promise.all([
          api.listTasks({ page, page_size: pageSize, status: status === "" ? undefined : status }),
          api.getOverview(),
        ]);
        setItems((current) => (sameJsonValue(current, data.items) ? current : data.items));
        setTotal((current) => (current === data.total ? current : data.total));
        setOverview((current) => (sameJsonValue(current, overviewData) ? current : overviewData));
      } catch (err) {
        if (background) return;
        const text = err instanceof Error ? err.message : "加载失败";
        setLoadError(text);
        message.error(text);
      } finally {
        if (!background) setLoading(false);
      }
    },
    [page, pageSize, status, message],
  );

  const retryLoad = useCallback(() => {
    void load();
  }, [load]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    api.listDicts().then(setDicts).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (isInspection) {
      form.setFieldsValue({ rule_network_element_type: undefined });
    } else {
      form.setFieldsValue({ province: undefined, operator: undefined, product: undefined });
    }
  }, [form, isInspection]);

  const sortedItems = useMemo(() => sortTasksForList(items), [items]);
  const distribution = useMemo(() => getOverviewDistribution(overview), [overview]);
  const busy = useMemo(() => items.some((t) => t.status === "pending" || t.status === "running"), [items]);
  usePolling(() => load(true), 2000, busy);

  const buildUploadForm = (): FormData | null => {
    if (!file) return null;
    const values = form.getFieldsValue();
    const packageKindValue = values.package_kind === "log_supplement" ? "log_supplement" : "inspection";
    const fd = new FormData();
    fd.append("package_file", file);
    fd.append("package_kind", packageKindValue);
    if (packageKindValue === "inspection") {
      if (values.province) fd.append("province", values.province);
      if (values.operator) fd.append("operator", values.operator);
      const product = normalizeProductValue(values.product);
      if (product) fd.append("product", product);
    } else {
      const ruleNetworkElementType = normalizeProductValue(values.rule_network_element_type);
      if (ruleNetworkElementType) {
        fd.append("rule_network_element_type", ruleNetworkElementType);
      }
    }
    return fd;
  };

  const closeUploadModal = () => {
    setUploadConflict(null);
    setProbedDuplicateId(null);
    setOpen(false);
    setFile(null);
    form.resetFields();
  };

  /** 覆盖同名任务：先清空既有现场，再用当前数据包从零全量重建（FR-024）。 */
  const overwriteAndRebuild = async (duplicateTaskId: string) => {
    const fd = buildUploadForm();
    if (!fd) return;
    setSubmitting(true);
    let cleared = false;
    try {
      try {
        await api.deleteTask(duplicateTaskId);
        cleared = true;
      } catch (err) {
        // 目标已不存在时继续覆盖，避免陈旧列表阻塞上传。
        if (!(err instanceof ApiError && err.code === "not_found")) throw err;
      }
      const created = await api.createTaskV3(fd);
      message.success("已覆盖同名数据包，开始全量重建");
      closeUploadModal();
      navigate(`/tasks/${created.task_id}`);
    } catch (err) {
      const reason =
        err instanceof ApiError && err.code === "task_busy"
          ? "任务正在排队或执行，请等执行结束后再覆盖重建"
          : err instanceof Error
            ? err.message
            : "覆盖重建失败";
      // 旧现场已清除但重建未提交时必须说清楚，避免任务无声消失。
      message.error(cleared ? `${reason}；原任务现场已清除，请重新选择数据包` : reason);
    } finally {
      setSubmitting(false);
    }
  };

  const confirmOverwrite = (duplicateTaskId: string) => {
    setProbedDuplicateId(duplicateTaskId);
    modal.confirm({
      title: "覆盖同名任务并全量重建？",
      content: `任务 ${duplicateTaskId} 的原数据包与巡检结果会被清除，随后使用当前数据包重新执行全部解压、数据准备与规则检查；该操作不可撤销。`,
      okText: "覆盖并重建",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => overwriteAndRebuild(duplicateTaskId),
    });
  };

  const submitUpload = async () => {
    if (!file) {
      message.warning("请选择数据压缩包");
      return;
    }
    try {
      await form.validateFields();
    } catch {
      return;
    }
    const fd = buildUploadForm();
    if (!fd) return;
    const previewTaskId = uploadPrecheck?.taskId ?? deriveTaskIdPreview(file.name);
    // 已知同名任务：先确认覆盖，不再上传整包后才报 checksum 冲突（FR-024）。
    if (overwriteTargetId) {
      confirmOverwrite(overwriteTargetId);
      return;
    }
    setSubmitting(true);
    try {
      // 同名任务可能不在当前页：提交前探测一次，命中即走覆盖确认，避免重复包被静默忽略。
      if (await taskExists(previewTaskId)) {
        confirmOverwrite(previewTaskId);
        return;
      }
      const created = await api.createTaskV3(fd);
      message.success("任务已创建，开始执行");
      closeUploadModal();
      navigate(`/tasks/${created.task_id}`);
    } catch (err) {
      if (err instanceof ApiError && err.code === "package_checksum_conflict") {
        // 探测未命中的兜底：冲突提示落在弹窗内，覆盖入口与保留现场的动作并列（FR-024）。
        setUploadConflict({ taskId: previewTaskId, message: err.message });
      } else if (
        err instanceof ApiError &&
        [
          "package_kind_conflict",
          "package_product_conflict",
          "package_rule_network_element_type_conflict",
          "invalid_rule_network_element_type",
          "metadata_not_applicable",
        ].includes(err.code)
      ) {
        message.error(`${err.code}：${err.message}`);
      } else {
        message.error(err instanceof Error ? err.message : "创建失败");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const rebuildTask = useCallback(
    async (taskId: string) => {
      try {
        await api.rebuildTask(taskId, { mode: "full", confirmed: true, trigger_source: "ui" });
        setRebuildGuidance(null);
        message.success("已受理重建");
        await load();
      } catch (err) {
        if (
          err instanceof ApiError &&
          (err.code === "package_missing" || err.code === "scene_cleaned")
        ) {
          setRebuildGuidance({ taskId, code: err.code, message: err.message });
          return;
        }
        message.error(err instanceof Error ? err.message : "重建失败");
      }
    },
    [load, message],
  );

  const confirmRebuild = (taskId: string) => {
    modal.confirm({
      title: "重建该任务？",
      content:
        "将删除并重建任务输出，重新解压并重算全部规则和 KPI 快照；该操作不可撤销。原始上传包只读，不会被修改。",
      okText: "重建",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => rebuildTask(taskId),
    });
  };

  const remove = useCallback(
    async (taskId: string) => {
      setDeleting((current) => ({ ...current, [taskId]: true }));
      try {
        await api.deleteTask(taskId);
        setDeleteErrors((current) => {
          if (!(taskId in current)) return current;
          const next = { ...current };
          delete next[taskId];
          return next;
        });
        message.success("任务已删除");
        await load();
      } catch (err) {
        const detail = err instanceof ApiError && err.code === "task_delete_failed" ? err.detail : undefined;
        if (
          detail &&
          typeof detail === "object" &&
          "task_id" in detail &&
          "locations" in detail &&
          "failed_path" in detail &&
          "reason" in detail
        ) {
          const failure = detail as TaskDeleteError;
          setDeleteErrors((current) => ({ ...current, [taskId]: failure }));
          return;
        }
        const fallback: TaskDeleteError = {
          task_id: taskId,
          locations: [`output/${taskId}`, `uploads/${taskId}`],
          failed_path: "-",
          reason: err instanceof Error ? err.message : "删除失败",
        };
        setDeleteErrors((current) => ({ ...current, [taskId]: fallback }));
      } finally {
        setDeleting((current) => ({ ...current, [taskId]: false }));
      }
    },
    [load, message],
  );

  const showUploadModal = (taskId?: string) => {
    const sourceTask = taskId
      ? items.find((item) => item.task_id === taskId) ?? sortedItems[0]
      : sortedItems[0];
    if (sourceTask) {
      form.setFieldsValue({
        province: sourceTask.customer_province ?? undefined,
        operator: sourceTask.customer_operator ?? undefined,
        product: sourceTask.customer_product ?? undefined,
        version: sourceTask.customer_version ?? undefined,
      });
    }
    setOpen(true);
  };

  const columns: ColumnsType<TaskSummary> = [
    {
      title: "任务",
      key: "task",
      width: 212,
      render: (_, record) => {
        const failureReason = getTaskFailureReason(record);
        return (
          <div className="task-table-task">
            <Flex align="center" gap={8} wrap="wrap">
              <Typography.Link
                strong
                className="task-table-name"
                title={record.name}
                onClick={() => navigate(`/tasks/${record.task_id}`)}
              >
                {record.name}
              </Typography.Link>
              <TaskStatusTag status={record.status} />
            </Flex>
            <Typography.Text code type="secondary" className="task-table-id" ellipsis>
              {record.task_id}
            </Typography.Text>
            {failureReason && (
              // 失败原因摘要本身即行内唯一日志入口，可点击进入失败日志（FR-008、FR-026、R5）
              <Typography.Link
                type="danger"
                className="task-table-reason"
                data-testid="task-failure-reason"
                aria-label={`失败原因：${failureReason}，查看失败日志`}
                title={`${failureReason}（点击查看失败日志）`}
                ellipsis
                onClick={() => navigate(`/tasks/${record.task_id}/logs`)}
              >
                失败原因：{failureReason}
              </Typography.Link>
            )}
          </div>
        );
      },
    },
    {
      title: "状态摘要",
      key: "stats",
      width: 140,
      render: (_, record) => <StatusDistribution stats={record.stats} />,
    },
    {
      // 数据准备状态就地可见，问题摘要与重试收进列内弹层（FR-011）。
      title: "数据准备",
      key: "preparation",
      width: 150,
      render: (_, record) => {
        const preparation = record.preparation;
        if (!preparation) {
          return <Typography.Text type="secondary">—</Typography.Text>;
        }
        const summary = getPreparationDisplay(preparation).summary;
        return (
          <Popover
            trigger="click"
            placement="left"
            overlayClassName="task-table-preparation-popover"
            content={<PreparationDetails preparation={preparation} />}
          >
            <Button
              type="text"
              size="small"
              className="task-table-preparation"
              data-testid="task-preparation-summary"
              title={summary}
            >
              {summary}
            </Button>
          </Popover>
        );
      },
    },
    {
      title: "元数据",
      key: "metadata",
      width: 130,
      render: (_, record) => (
        // 列表行平铺前 3 项有值元数据，其余进"更多元数据"；详情 Hero 仍为 4 项（FR-011、FR-014）。
        <MetadataList items={getTaskMetadataTags(record, dicts)} maxVisible={3} />
      ),
    },
    {
      // 创建时间 / 最后运行 / 任务时长合并为单列，层级为 耗时 → 最后运行 → 创建（FR-006、FR-007）。
      title: "时间",
      key: "time",
      width: 230,
      render: (_, record) => {
        const created = formatFullTime(record.created_at);
        const lastRun = formatFullTime(record.last_run_at);
        return (
          <div className="task-table-time" data-testid="task-time">
            {/* 时长取最近一次运行；运行中不展示上一次耗时，未运行显示占位（FR-008、SC-004）。 */}
            <Typography.Text
              strong
              className={`task-table-duration ${TABULAR_NUMERIC_CLASS}`}
              data-testid="task-duration"
            >
              <span className="task-table-time-label">耗时</span>{" "}
              {getTaskDurationDisplay(record)}
            </Typography.Text>
            <Typography.Text
              className={`task-table-time-line ${TABULAR_NUMERIC_CLASS}`}
              data-testid="task-last-run"
            >
              <span className="task-table-time-label">最后运行</span> {lastRun}
            </Typography.Text>
            <Typography.Text
              type="secondary"
              className={`task-table-time-created ${TABULAR_NUMERIC_CLASS}`}
              data-testid="task-created-at"
            >
              <span className="task-table-time-label">创建</span> {created}
            </Typography.Text>
          </div>
        );
      },
    },
    {
      title: "操作",
      key: "actions",
      // 260 容不下删除失败重试入口（约 276px），280 保证任何状态下操作都单行平铺不换行。
      width: 280,
      align: "right",
      fixed: "right",
      render: (_, record) => {
        const isFailed = record.status === "failed";
        const canReport = record.status === "completed";
        const canRebuild = record.status === "completed" || record.status === "failed";
        const openLogs = () => navigate(`/tasks/${record.task_id}/logs`);
        const openReport = () => navigate(`/tasks/${record.task_id}/report`);
        const deleteError = deleteErrors[record.task_id];
        return (
          // 不换行约束显式落到 DOM（Space 默认不换行）与样式（.task-table-actions）（FR-015、契约 §4）。
          <Space size={0} className="task-table-actions">
            {/* 行内操作全部平铺常驻，不再收进 ⋯ 菜单（2026-10-13 修订）；重建与删除保留二次确认（FR-012、FR-026）。 */}
            <Button type="link" size="small" onClick={() => navigate(`/tasks/${record.task_id}`)}>
              详情
            </Button>
            {isFailed ? (
              <Button type="link" size="small" onClick={openLogs}>
                失败日志
              </Button>
            ) : (
              <Button
                type="link"
                size="small"
                disabled={!canReport}
                title={canReport ? undefined : "任务执行中不可查看报告"}
                onClick={openReport}
              >
                报告
              </Button>
            )}
            {canRebuild && (
              <Button
                type="link"
                size="small"
                danger
                onClick={() => confirmRebuild(record.task_id)}
              >
                重建
              </Button>
            )}
            {deleteError && (
              // 删除失败必须就地可见并可重试，不再依赖行展开（FR-011、FR-026）。
              <Popover
                trigger="click"
                placement="topRight"
                content={
                  <TaskDeletePanel
                    taskId={record.task_id}
                    error={deleteError}
                    retrying={Boolean(deleting[record.task_id])}
                    onRetry={(id) => void remove(id)}
                  />
                }
              >
                <Button type="link" size="small" danger data-testid="task-delete-failed">
                  删除失败
                </Button>
              </Popover>
            )}
            <Button
              type="link"
              size="small"
              danger
              onClick={() => {
                modal.confirm({
                  title: "删除任务（含现场数据）？",
                  content: "删除后无法恢复。",
                  okText: "删除",
                  okButtonProps: { danger: true },
                  cancelText: "取消",
                  onOk: () => remove(record.task_id),
                });
              }}
            >
              删除
            </Button>
          </Space>
        );
      },
    },
  ];

  return (
    <Flex vertical gap={16}>
      <PageHeader
        title="巡检任务"
        description="按异常优先查看任务结果，失败原因直接显示在任务行内。"
        actions={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => showUploadModal()}>
            上传数据包
          </Button>
        }
      />

      <Card data-testid="task-overview" styles={{ body: { padding: "16px 20px" } }}>
        <div className="task-overview">
          <div className="task-overview-metrics">
            {OVERVIEW_METRICS.map((metric) => {
              const value = getOverviewMetricValue(overview, metric.key);
              return (
                <div key={metric.key} className="task-overview-metric" data-overview-metric={metric.key}>
                  <div className="task-overview-value">{value === null ? "—" : value.toLocaleString()}</div>
                  <div className="task-overview-label">
                    <span>{metric.label}</span>
                    <Tooltip title={`${metric.description}（${metric.scope}）`}>
                      <InfoCircleOutlined
                        className="task-overview-info"
                        role="img"
                        aria-label={`${metric.label}口径说明`}
                      />
                    </Tooltip>
                  </div>
                </div>
              );
            })}
          </div>
          <div className="task-overview-divider" />
          <div className="task-overview-status">
            <div className="task-overview-label">规则结果状态分布</div>
            {distribution ? (
              <StatusDistribution
                stats={distribution}
                variant="full"
                emphasis="overview"
                emptyText="暂无规则结果"
              />
            ) : (
              <Typography.Text type="secondary">统计数据加载中</Typography.Text>
            )}
          </div>
        </div>
      </Card>

      {rebuildGuidance && (
        <Alert
          type="warning"
          showIcon
          data-testid={`task-rebuild-guidance-${rebuildGuidance.taskId}`}
          message={
            <Flex align="center" gap={8} wrap="wrap">
              <Typography.Text strong>任务无法直接重建</Typography.Text>
              <Typography.Text code>{rebuildGuidance.code}</Typography.Text>
            </Flex>
          }
          description={
            <Flex align="center" gap={12} wrap="wrap">
              <Typography.Text>
                {rebuildGuidance.message}。请重新上传同名包并覆盖重建。
              </Typography.Text>
              <Button size="small" onClick={() => showUploadModal(rebuildGuidance.taskId)}>
                重新上传同名包
              </Button>
            </Flex>
          }
        />
      )}

      <Card
        title={
          <Flex align="center" gap={8}>
            <Typography.Text strong>任务列表</Typography.Text>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              共 {total} 个任务
            </Typography.Text>
          </Flex>
        }
        extra={
          <Flex align="center" gap={12} wrap>
            <DensitySegmented value={density} onChange={setDensity} />
            <Segmented
              aria-label="任务状态快捷筛选"
              options={STATUS_FILTER_OPTIONS}
              value={status}
              onChange={(value) => {
                setStatus(value as TaskStatus | "");
                setPage(1);
              }}
            />
          </Flex>
        }
      >
        <Flex vertical gap={12}>
          {loading && items.length === 0 && !loadError && <PageSkeleton rows={3} />}
          {loadError && items.length === 0 && (
            <LoadErrorState description={loadError} onRetry={retryLoad} retrying={loading} />
          )}
          {!loadError && (
            <Table<TaskSummary>
              className={`task-table density-${density}`}
              size={tableSize}
              rowKey="task_id"
              columns={columns}
              dataSource={sortedItems}
              loading={loading && items.length > 0}
              pagination={false}
              locale={{
                emptyText: (
                  <EmptyState
                    description="暂无巡检任务，先上传一个数据包开始巡检。"
                    action={
                      <Button icon={<PlusOutlined />} onClick={() => showUploadModal()}>
                        上传数据包
                      </Button>
                    }
                  />
                ),
              }}
              // 6 列合计 1142px：1440 视口实测可用 1142px（与 031/033 verification 同口径），不出现表格内部横向滚动（FR-002）。
              scroll={{ x: 1142 }}
            />
          )}

          <Flex justify="flex-end">
            <Pagination
              current={page}
              pageSize={pageSize}
              total={total}
              showSizeChanger
              showTotal={(value) => `共 ${value} 个任务`}
              onChange={(p, ps) => {
                setPage(p);
                setPageSize(ps);
              }}
            />
          </Flex>
        </Flex>
      </Card>

      <Modal
        title="上传数据包（一个压缩包 = 一个任务）"
        open={open}
        centered
        confirmLoading={submitting}
        styles={{ body: { maxHeight: "calc(100vh - 180px)", overflowY: "auto" } }}
        onOk={() => void submitUpload()}
        okButtonProps={{
          disabled: !file || !uploadPrecheck?.validation.valid || submitting,
        }}
        onCancel={closeUploadModal}
        okText={overwriteTargetId ? "覆盖并重建" : isInspection ? "提交巡检" : "提交日志包"}
        cancelText="取消"
      >
        <Form form={form} layout="vertical">
          <Form.Item label="数据压缩包" required>
            <Upload.Dragger
              maxCount={1}
              accept=".zip,.tar,.gz,.tgz,.tar.gz"
              beforeUpload={(f) => {
                setFile(f);
                setUploadConflict(null);
                setProbedDuplicateId(null);
                return false;
              }}
              onRemove={() => {
                setFile(null);
                setUploadConflict(null);
                setProbedDuplicateId(null);
              }}
            >
              <p>点击或拖拽压缩包到此处</p>
              <p style={{ color: "#999", fontSize: 12 }}>zip / tar.gz，默认上限 2GB</p>
            </Upload.Dragger>
          </Form.Item>
          {uploadConflict && (
            <div className="upload-conflict" data-testid="upload-conflict">
              <Alert
                type="error"
                showIcon
                message="同名任务已存在，数据包 checksum 不同"
                description={
                  <Flex vertical gap={8}>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      任务 {uploadConflict.taskId} 已使用另一个数据包。覆盖将清除该任务的原数据包与巡检结果，
                      并用当前数据包全量重建；也可以修改本地文件名后重新选择，或直接查看已有任务。
                    </Typography.Text>
                    <Space size={8} wrap>
                      <Button
                        size="small"
                        type="primary"
                        danger
                        onClick={() => confirmOverwrite(uploadConflict.taskId)}
                      >
                        覆盖并全量重建
                      </Button>
                      <Button
                        size="small"
                        icon={<RedoOutlined />}
                        onClick={() => {
                          setFile(null);
                          setUploadConflict(null);
                          message.info("请修改本地压缩包文件名后重新选择数据包");
                        }}
                      >
                        修改文件名
                      </Button>
                      <Button
                        size="small"
                        type="link"
                        onClick={() => {
                          const taskId = uploadConflict.taskId;
                          setOpen(false);
                          setFile(null);
                          setUploadConflict(null);
                          form.resetFields();
                          navigate(`/tasks/${taskId}`);
                        }}
                      >
                        查看已有任务
                      </Button>
                    </Space>
                  </Flex>
                }
              />
            </div>
          )}
          {uploadPrecheck && (
            <div
              className="upload-precheck"
              data-testid="upload-precheck"
              data-precheck-valid={uploadPrecheck.validation.valid ? "true" : "false"}
            >
              <Flex vertical gap={6}>
                <Flex align="center" gap={8} wrap="wrap">
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    任务 ID 预览
                  </Typography.Text>
                  <Typography.Text
                    code
                    className="upload-precheck-task-id"
                    data-testid="upload-task-id-preview"
                  >
                    {uploadPrecheck.taskId}
                  </Typography.Text>
                </Flex>
                <Flex align="center" gap={8} wrap="wrap">
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    文件大小
                  </Typography.Text>
                  <Typography.Text data-testid="upload-file-size">
                    {uploadPrecheck.fileSize}
                  </Typography.Text>
                </Flex>
                <Alert
                  type={uploadPrecheck.validation.valid ? "success" : "error"}
                  showIcon
                  message={
                    uploadPrecheck.validation.valid
                      ? "校验通过，可以提交"
                      : "校验未通过，请先修正后再提交"
                  }
                  description={
                    uploadPrecheck.validation.valid ? undefined : (
                      <ul className="upload-precheck-reasons">
                        {uploadPrecheck.validation.messages.map((reason) => (
                          <li key={reason}>{reason}</li>
                        ))}
                      </ul>
                    )
                  }
                />
              </Flex>
            </div>
          )}
          {overwriteTargetId && (
            <div className="upload-duplicate-hint" data-testid="upload-existing-task-hint">
              <Flex align="center" gap={8} wrap="wrap">
                <InfoCircleOutlined className="upload-duplicate-icon" role="img" aria-label="同名任务提示" />
                <Typography.Text style={{ fontSize: 12 }}>
                  同名任务已存在：提交将覆盖原数据包并全量重建，原任务结果会被清除。
                </Typography.Text>
                <Button
                  size="small"
                  type="link"
                  style={{ paddingInline: 0 }}
                  onClick={() => {
                    closeUploadModal();
                    navigate(`/tasks/${overwriteTargetId}`);
                  }}
                >
                  查看已有任务
                </Button>
              </Flex>
            </div>
          )}
          <Form.Item label="包类型" name="package_kind" initialValue="inspection">
            <Select
              aria-label="包类型"
              options={[
                { value: "inspection", label: "巡检包" },
                { value: "log_supplement", label: "日志补充包" },
              ]}
            />
          </Form.Item>
          {isInspection ? (
            <>
              <Form.Item
                label="省份"
                name="province"
                preserve={false}
                rules={[{ required: true, message: "请选择省份" }]}
              >
                <Select
                  aria-label="省份"
                  allowClear
                  placeholder="选择省份"
                  options={dictOptions(dicts?.province)}
                />
              </Form.Item>
              <Form.Item
                label="运营商"
                name="operator"
                preserve={false}
                rules={[{ required: true, message: "请选择运营商" }]}
              >
                <Select
                  aria-label="运营商"
                  allowClear
                  placeholder="选择运营商"
                  options={dictOptions(dicts?.operator)}
                />
              </Form.Item>
              <Form.Item
                label="网元类型"
                name="product"
                preserve={false}
                rules={[
                  { required: true, message: "请选择网元类型" },
                  {
                    validator: async (_, value) => {
                      const product = normalizeProductValue(value);
                      if (!product || product === "UMF" || product === "CSP") return;
                      throw new Error("网元类型只支持 UMF 或 CSP");
                    },
                  },
                ]}
              >
                <Select
                  aria-label="网元类型"
                  allowClear
                  placeholder="选择网元类型"
                  options={dictOptions(dicts?.product)}
                />
              </Form.Item>
            </>
          ) : (
            <>
              <Alert
                type="info"
                showIcon
                message="日志补充包不采集设备信息"
                description="不需要省份、运营商和网元类型；版本只从巡检包的 LST ME.txt 获取。"
              />
              <Form.Item
                label="规则适用网元类型"
                name="rule_network_element_type"
                preserve={false}
                initialValue=""
                extra="仅用于匹配业务规则，不写入网元类型字段、分类 profile 或设备台账。"
              >
                <Select
                  aria-label="规则适用网元类型"
                  allowClear
                  options={[
                    { value: "", label: "不指定" },
                    ...dictOptions(dicts?.product),
                  ]}
                />
              </Form.Item>
            </>
          )}
        </Form>
      </Modal>
    </Flex>
  );
}

function dictOptions(items?: Array<{ code: string; name?: string }>) {
  return (items ?? []).map((d) => ({ value: d.code, label: d.name || d.code }));
}
