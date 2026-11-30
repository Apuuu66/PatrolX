import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  makeKpiEvidenceV7,
  makeMetricResult,
  type KpiMetricEvidenceV7,
} from "../../test/kpiV7Fixtures";
import { KpiEvidenceDrawer } from "./KpiEvidenceDrawer";

const mocks = vi.hoisted(() => {
  class ApiError extends Error {
    code: string;
    status: number;
    detail?: unknown;

    constructor(code: string, message: string, status = 400, detail?: unknown) {
      super(message);
      this.name = "ApiError";
      this.code = code;
      this.status = status;
      this.detail = detail;
    }
  }

  const setOption = vi.fn();
  const resize = vi.fn();
  const dispose = vi.fn();
  const init = vi.fn(() => ({ setOption, resize, dispose }));

  return {
    ApiError,
    getKpiMetricEvidenceV7: vi.fn(),
    init,
    setOption,
    resize,
    dispose,
  };
});

vi.mock("../../api/http", () => ({ ApiError: mocks.ApiError }));
vi.mock("../../api/kpiV7", () => ({ getKpiMetricEvidenceV7: mocks.getKpiMetricEvidenceV7 }));
vi.mock("../../lib/echarts", () => ({ default: { init: mocks.init } }));

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolveValue, rejectValue) => {
    resolve = resolveValue;
    reject = rejectValue;
  });
  return { promise, resolve, reject };
}

function makeSecondResult() {
  return makeMetricResult({
    metric_result_id: "result-b",
    object: { object_key: "pod-b", display_name: "pod-b" },
  });
}

describe("KpiEvidenceDrawer", () => {
  beforeEach(() => {
    mocks.getKpiMetricEvidenceV7.mockReset();
    mocks.init.mockClear();
    mocks.setOption.mockClear();
    mocks.resize.mockClear();
    mocks.dispose.mockClear();
  });

  it("关闭状态不请求 evidence", () => {
    render(<KpiEvidenceDrawer taskId="task-1" metricResult={null} onClose={() => {}} />);

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(mocks.getKpiMetricEvidenceV7).not.toHaveBeenCalled();
  });

  it("打开后只请求目标指标证据并展示加载耗时、趋势与来源", async () => {
    const pending = deferred<KpiMetricEvidenceV7>();
    mocks.getKpiMetricEvidenceV7.mockReturnValueOnce(pending.promise);

    render(
      <KpiEvidenceDrawer
        taskId="task-1"
        metricResult={makeMetricResult()}
        generationId="g-1"
        onClose={() => {}}
      />,
    );

    expect(await screen.findByRole("status")).toBeTruthy();
    expect(mocks.getKpiMetricEvidenceV7).toHaveBeenCalledWith("task-1", "result-cpu", "g-1");

    await act(async () => {
      pending.resolve(makeKpiEvidenceV7());
    });

    const dialog = await screen.findByRole("dialog", { name: "CPU Max Usage(%)证据" });
    expect(within(dialog).getByText(/加载耗时 \d+ ms/)).toBeTruthy();
    expect(within(dialog).getByText("kpi/cpu.csv")).toBeTruthy();
    expect(within(dialog).getByText("96 行")).toBeTruthy();
    expect(
      within(dialog).getByRole("img", { name: "CPU Max Usage(%)最近 3 天趋势图" }),
    ).toBeTruthy();
    expect(mocks.init).toHaveBeenCalled();
    expect(mocks.setOption).toHaveBeenCalled();
  });

  it("证据不可用时展示具体原因且可以重试", async () => {
    const user = userEvent.setup();
    mocks.getKpiMetricEvidenceV7.mockRejectedValueOnce(
      new mocks.ApiError("kpi_evidence_unavailable", "证据文件缺失", 424, {
        reason: "file_missing",
      }),
    );

    render(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeMetricResult()} onClose={() => {}} />,
    );

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("证据文件缺失");
    expect(alert.textContent).not.toBe("");

    mocks.getKpiMetricEvidenceV7.mockResolvedValueOnce(makeKpiEvidenceV7());
    await user.click(screen.getByRole("button", { name: "重试加载证据" }));

    expect(await screen.findByRole("dialog", { name: "CPU Max Usage(%)证据" })).toBeTruthy();
    expect(mocks.getKpiMetricEvidenceV7).toHaveBeenCalledTimes(2);
  });

  it("切换目标后清空旧对象并丢弃迟到响应", async () => {
    const firstPending = deferred<KpiMetricEvidenceV7>();
    const secondPending = deferred<KpiMetricEvidenceV7>();
    mocks.getKpiMetricEvidenceV7
      .mockReturnValueOnce(firstPending.promise)
      .mockReturnValueOnce(secondPending.promise);

    const { rerender } = render(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeMetricResult()} onClose={() => {}} />,
    );
    rerender(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeSecondResult()} onClose={() => {}} />,
    );

    expect(screen.queryByTestId("kpi-v7-evidence-object")).toBeNull();
    await act(async () => {
      firstPending.resolve(
        makeKpiEvidenceV7({ object: { object_key: "pod-a", display_name: "pod-a" } }),
      );
    });
    expect(screen.queryByTestId("kpi-v7-evidence-object")).toBeNull();

    await act(async () => {
      secondPending.resolve(
        makeKpiEvidenceV7({ object: { object_key: "pod-b", display_name: "pod-b" } }),
      );
    });

    expect((await screen.findByTestId("kpi-v7-evidence-object")).textContent).toBe("pod-b");
    expect(screen.queryByText("pod-a")).toBeNull();
  });

  it("关闭后迟到的失败响应不会污染下一次打开", async () => {
    const firstPending = deferred<KpiMetricEvidenceV7>();
    const secondPending = deferred<KpiMetricEvidenceV7>();
    mocks.getKpiMetricEvidenceV7
      .mockReturnValueOnce(firstPending.promise)
      .mockReturnValueOnce(secondPending.promise);

    const { rerender } = render(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeMetricResult()} onClose={() => {}} />,
    );
    rerender(<KpiEvidenceDrawer taskId="task-1" metricResult={null} onClose={() => {}} />);
    rerender(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeSecondResult()} onClose={() => {}} />,
    );

    await act(async () => {
      firstPending.reject(
        new mocks.ApiError("kpi_evidence_unavailable", "证据文件损坏", 424, {
          reason: "file_corrupt",
        }),
      );
    });
    expect(screen.queryByRole("alert")).toBeNull();

    await act(async () => {
      secondPending.resolve(
        makeKpiEvidenceV7({ object: { object_key: "pod-b", display_name: "pod-b" } }),
      );
    });

    expect((await screen.findByTestId("kpi-v7-evidence-object")).textContent).toBe("pod-b");
  });

  it("窗口内无数据点时展示空状态而不是空白", async () => {
    mocks.getKpiMetricEvidenceV7.mockResolvedValueOnce(
      makeKpiEvidenceV7({ empty_state: "no_points", points: [], daily_summary: [] }),
    );

    render(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeMetricResult()} onClose={() => {}} />,
    );

    expect(await screen.findByText("窗口内无数据点")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("Escape 关闭并把焦点还给触发元素", async () => {
    const user = userEvent.setup();
    mocks.getKpiMetricEvidenceV7.mockResolvedValue(makeKpiEvidenceV7());
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    trigger.focus();
    const onClose = vi.fn();

    const { rerender } = render(
      <KpiEvidenceDrawer taskId="task-1" metricResult={makeMetricResult()} onClose={onClose} />,
    );
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);

    rerender(<KpiEvidenceDrawer taskId="task-1" metricResult={null} onClose={onClose} />);
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });
});
