import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { describe, expect, it } from "vitest";

import type { RuleFinding } from "../api/http";
import { FindingItem } from "./FindingItem";

function makeFinding(overrides: Partial<RuleFinding> = {}): RuleFinding {
  return {
    finding_id: "finding-1",
    title: "未清除且反复的告警：1051 / UMF核心服务",
    severity: "critical",
    source_file: "alarm/alarm_history_202609.csv",
    evidence: "出现 3 次（已清除 0 / 未清除 3）；最短复发间隔 600 秒",
    details: "判定为 未清除且反复",
    recommendation: "优先处置未清除且反复的告警",
    metrics: null,
    ...overrides,
  } as RuleFinding;
}

function renderItem(finding: RuleFinding) {
  return render(
    <App>
      <FindingItem finding={finding} />
    </App>,
  );
}

describe("FindingItem", () => {
  it("告警类键值证据折叠为对象与规模摘要，不把布尔标记堆到标题行", () => {
    const { container } = renderItem(
      makeFinding({
        title: "告警反复风险：Failed to Synchronize Time with the NTP Server",
        evidence:
          "line_no=2039; app_name=MKTHUHCSPW26; alarm_id=135905; alarm_name=Failed to Synchronize Time with the NTP Server; lifecycle_count=1; raw_repeat_times_total=41695; estimated_report_total=41696; repeat_reporting=true; rapid_recurrence=false",
      }),
    );

    const summary = screen.getByTestId("finding-item").textContent;
    expect(summary).toContain("app_nameMKTHUHCSPW26");
    expect(summary).toContain("lifecycle_count1");
    expect(summary).toContain("estimated_report_total41696");
    expect(summary).not.toContain("repeat_reportingtrue");
    expect(summary).not.toContain("alarm_id135905");

    const values = Array.from(
      container.querySelectorAll(".rule-finding-summary-value"),
    ).map((node) => node.textContent);
    expect(values).toHaveLength(3);
  });
  it("默认折叠为一行摘要，展开后按来源 / 证据 / 详情 / 建议分行渲染并高亮数值", async () => {
    const user = userEvent.setup();
    const { container } = renderItem(makeFinding());

    // 折叠态：只有标题行和关键摘要，完整字段不渲染。
    expect(
      screen.getByTestId("finding-item-toggle").getAttribute("aria-expanded"),
    ).toBe("false");
    expect(
      container.querySelector('[data-testid="finding-field-source"]'),
    ).toBeNull();
    expect(screen.getByTestId("finding-item").textContent).toContain(
      "出现3 次（已清除 0 / 未清除 3）",
    );
    expect(screen.getByTestId("finding-item").textContent).toContain(
      "未清除且反复的告警：1051 / UMF核心服务",
    );

    await user.click(screen.getByTestId("finding-item-toggle"));
    expect(
      screen.getByTestId("finding-item-toggle").getAttribute("aria-expanded"),
    ).toBe("true");

    expect(screen.getByTestId("finding-field-source").textContent).toContain(
      "alarm/alarm_history_202609.csv",
    );
    expect(screen.getByTestId("finding-field-details").textContent).toContain(
      "未清除且反复",
    );
    expect(
      screen.getByTestId("finding-field-recommendation").textContent,
    ).toContain("优先处置");

    const parts = container.querySelectorAll("[data-evidence-part]");
    expect(parts).toHaveLength(2);
    expect(parts[0]!.textContent).toBe("出现3 次（已清除 0 / 未清除 3）");
    expect(parts[1]!.textContent).toBe("最短复发间隔600 秒");

    const highlights = Array.from(
      container.querySelectorAll(".rule-finding-highlight"),
    ).map((node) => node.textContent);
    expect(highlights).toContain("3 次");
    expect(highlights).toContain("0");
    expect(highlights).toContain("3");

    await user.click(screen.getByTestId("finding-item-toggle"));
    expect(
      container.querySelector('[data-testid="finding-field-source"]'),
    ).toBeNull();
  });

  it("超过 4 行证据默认折叠，展开后可查看全部分段", async () => {
    const user = userEvent.setup();
    const evidence = Array.from(
      { length: 5 },
      (_, index) => `分组 105${index}；出现 ${index} 次`,
    ).join("；");
    const { container } = renderItem(makeFinding({ evidence }));

    await user.click(screen.getByTestId("finding-item-toggle"));

    const collapsedCount = container.querySelectorAll(
      "[data-evidence-part]",
    ).length;
    expect(collapsedCount).toBeGreaterThan(0);
    expect(collapsedCount).toBeLessThan(10);

    const toggle = screen.getByRole("button", { name: "展开其余证据" });

    await user.click(toggle);
    expect(container.querySelectorAll("[data-evidence-part]")).toHaveLength(10);
    await user.click(screen.getByRole("button", { name: "收起证据" }));
    expect(
      container.querySelectorAll("[data-evidence-part]").length,
    ).toBeLessThan(10);
  });

  it("未超过 4 行证据时不渲染证据折叠入口", async () => {
    const user = userEvent.setup();
    renderItem(makeFinding());
    await user.click(screen.getByTestId("finding-item-toggle"));
    expect(
      screen.queryByRole("button", { name: /展开其余证据|收起证据/ }),
    ).toBeNull();
  });

  it("无法识别键值时降级为自由文本分段，不丢信息", async () => {
    const user = userEvent.setup();
    const { container } = renderItem(
      makeFinding({
        evidence: "结构未知的A段；结构未知的B段",
        details: null,
        recommendation: null,
      }),
    );

    await user.click(screen.getByTestId("finding-item-toggle"));

    const parts = Array.from(
      container.querySelectorAll("[data-evidence-part]"),
    ).map((node) => node.textContent);
    expect(parts).toEqual(["结构未知的A段", "结构未知的B段"]);
    expect(screen.queryByTestId("finding-field-details")).toBeNull();
    expect(screen.queryByTestId("finding-field-recommendation")).toBeNull();
  });
});
