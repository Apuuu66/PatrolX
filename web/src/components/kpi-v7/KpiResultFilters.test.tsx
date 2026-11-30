import { useState } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type {
  KpiMetricResultV7,
  KpiResultMeasurementUnitV7,
} from "../../api/kpiV7";
import {
  makeBehaviorMetric,
  makeMeasurementUnit,
  makeMetricResult,
} from "../../test/kpiV7Fixtures";
import {
  EMPTY_KPI_RESULT_FILTER,
  filterMetricResults,
  type KpiResultFilterState,
} from "./kpiV7Filters";
import { KpiResultFilters } from "./KpiResultFilters";

const TAG_TEAM = { tag_id: "tag-team", code: "team_focus", name: "团队关注", color: null };
const TAG_MEDIA = { tag_id: "tag-media", code: "media", name: "媒体", color: null };
const TAG_CORE = { tag_id: "tag-core", code: "core", name: "核心", color: null };

function Harness({
  items,
  measurementUnits,
}: {
  items: readonly KpiMetricResultV7[];
  measurementUnits?: readonly KpiResultMeasurementUnitV7[];
}) {
  const [value, setValue] = useState<KpiResultFilterState>(EMPTY_KPI_RESULT_FILTER);
  const filtered = filterMetricResults(items, value);
  return (
    <>
      <KpiResultFilters
        items={items}
        measurementUnits={measurementUnits}
        value={value}
        onChange={setValue}
      />
      <div data-testid="filtered-ids">
        {filtered.map((item) => item.metric_result_id).join(",")}
      </div>
    </>
  );
}

function filteredIds(): string {
  return screen.getByTestId("filtered-ids").textContent ?? "";
}

describe("KpiResultFilters", () => {
  it("主行为与附加标签是独立维度，组合筛选取交集", async () => {
    const user = userEvent.setup();
    const cpuMedia = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "cpu-media",
      status: "attention",
      additional_tags: [TAG_MEDIA],
    });
    const cpuPlain = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "cpu-plain",
      status: "attention",
      additional_tags: [],
    });
    const successMedia = makeBehaviorMetric("success_rate", {
      metric_result_id: "success-media",
      status: "attention",
      additional_tags: [TAG_MEDIA],
    });

    render(<Harness items={[cpuMedia, cpuPlain, successMedia]} />);

    await user.selectOptions(screen.getByLabelText("主行为"), "cpu_guard");
    expect(filteredIds()).toBe("cpu-media,cpu-plain");

    await user.click(within(screen.getByRole("group", { name: "附加标签" })).getByRole("checkbox", { name: "媒体" }));
    expect(filteredIds()).toBe("cpu-media");
  });

  it("团队关注只是普通附加标签，不建立独立筛选关系", async () => {
    const user = userEvent.setup();
    const teamItem = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "team-item",
      status: "attention",
      additional_tags: [TAG_TEAM],
    });
    const mediaItem = makeBehaviorMetric("memory_guard", {
      metric_result_id: "media-item",
      status: "attention",
      additional_tags: [TAG_MEDIA],
    });

    render(<Harness items={[teamItem, mediaItem]} />);

    expect(Object.keys(EMPTY_KPI_RESULT_FILTER).sort()).toEqual([
      "keyword",
      "measurementUnitId",
      "primaryBehavior",
      "tagIds",
    ]);

    const tagGroup = screen.getByRole("group", { name: "附加标签" });
    await user.click(within(tagGroup).getByRole("checkbox", { name: "团队关注" }));
    expect(filteredIds()).toBe("team-item");
    expect(screen.queryByRole("checkbox", { name: /团队关注/ })).toBe(
      within(tagGroup).getByRole("checkbox", { name: "团队关注" }),
    );
  });

  it("多个附加标签使用同时满足语义", async () => {
    const user = userEvent.setup();
    const bothTags = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "both-tags",
      status: "attention",
      additional_tags: [TAG_MEDIA, TAG_CORE],
    });
    const onlyMedia = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "only-media",
      status: "attention",
      additional_tags: [TAG_MEDIA],
    });

    render(<Harness items={[bothTags, onlyMedia]} />);

    const tagGroup = screen.getByRole("group", { name: "附加标签" });
    await user.click(within(tagGroup).getByRole("checkbox", { name: "媒体" }));
    await user.click(within(tagGroup).getByRole("checkbox", { name: "核心" }));
    expect(filteredIds()).toBe("both-tags");
  });

  it("测量单元单选与关键字搜索可组合，关键字匹配指标、对象或标签", async () => {
    const user = userEvent.setup();
    const podUnit = makeMeasurementUnit();
    const containerUnit = makeMeasurementUnit({
      measurement_unit_id: "container_metric_unit",
      measurement_unit_name: "Container Metric Unit",
      measurement_unit_name_en: "Container Metric Unit",
      measurement_unit_type: "container_metric_unit",
    });
    const pod = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "pod-item",
      status: "attention",
      measurement_unit_id: "pod_metric_unit",
      object: { object_key: "pod-alpha", display_name: "pod-alpha" },
      additional_tags: [TAG_MEDIA],
    });
    const container = makeBehaviorMetric("success_rate", {
      metric_result_id: "container-item",
      status: "attention",
      measurement_unit_id: "container_metric_unit",
      object: { object_key: "container-beta", display_name: "container-beta" },
      additional_tags: [TAG_TEAM],
    });

    render(<Harness items={[pod, container]} measurementUnits={[podUnit, containerUnit]} />);

    await user.selectOptions(screen.getByLabelText("测量单元"), "container_metric_unit");
    expect(filteredIds()).toBe("container-item");

    await user.selectOptions(screen.getByLabelText("测量单元"), "pod_metric_unit");
    await user.type(screen.getByLabelText("关键字"), "pod-alpha");
    expect(filteredIds()).toBe("pod-item");

    await user.clear(screen.getByLabelText("关键字"));
    await user.type(screen.getByLabelText("关键字"), "媒体");
    expect(filteredIds()).toBe("pod-item");

    await user.clear(screen.getByLabelText("关键字"));
    await user.type(screen.getByLabelText("关键字"), "container-beta");
    expect(filteredIds()).toBe("");
  });

  it("重置筛选恢复全部结果，且无筛选时重置按钮不可用", async () => {
    const user = userEvent.setup();
    const first = makeBehaviorMetric("cpu_guard", {
      metric_result_id: "first",
      status: "attention",
      additional_tags: [TAG_MEDIA],
    });
    const second = makeMetricResult({
      metric_result_id: "second",
      status: "attention",
      additional_tags: [],
    });

    render(<Harness items={[first, second]} />);

    const reset = screen.getByRole("button", { name: "重置筛选" });
    expect(reset.hasAttribute("disabled")).toBe(true);

    await user.click(
      within(screen.getByRole("group", { name: "附加标签" })).getByRole("checkbox", { name: "媒体" }),
    );
    expect(filteredIds()).toBe("first");
    expect(screen.getByTestId("kpi-v7-filter-count").textContent).toContain("1 项");

    await user.click(screen.getByRole("button", { name: "重置筛选" }));
    expect(filteredIds()).toBe("first,second");
    expect(screen.getByTestId("kpi-v7-filter-count").textContent).toContain("2 项");
  });
});
