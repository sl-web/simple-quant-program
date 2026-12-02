import * as echarts from "echarts/core";
import { LineChart, PieChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useMemo, useRef } from "react";
import type { EChartsCoreOption } from "echarts/core";
import { pct } from "../lib/format";

echarts.use([LineChart, PieChart, GridComponent, TooltipComponent, CanvasRenderer]);

const COLOR_ACCENT = "#1E4E79";
const COLOR_BENCH = "#B4B9BF";
const COLOR_UP = "#C0392B";
const COLOR_MUTED = "#969BA1";
const COLOR_GRID = "#ECEDEA";

const SERIES_COLORS: Record<string, string> = {
  "510300": "#1E4E79",
  "510500": "#3C7FB1",
  "159915": "#4C8C5A",
  "513100": "#7A6BA8",
  "518880": "#C08A2E",
  "511010": "#9AA6B2",
};

const FALLBACK_COLORS = ["#1E4E79", "#3C7FB1", "#4C8C5A", "#7A6BA8", "#C08A2E", "#9AA6B2"];

export function colorOf(code: string, index = 0): string {
  return SERIES_COLORS[code] ?? FALLBACK_COLORS[index % FALLBACK_COLORS.length];
}

function useChart(option: EChartsCoreOption) {
  const ref = useRef<HTMLDivElement | null>(null);
  const instance = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current);
    instance.current = chart;
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      chart.dispose();
      instance.current = null;
    };
  }, []);

  useEffect(() => {
    instance.current?.setOption(option, true);
  }, [option]);

  return ref;
}

function axisLabelInterval(length: number, target = 6): number {
  return Math.max(0, Math.floor(length / target) - 1);
}

export function EquityChart({
  dates,
  strategy,
  benchmark,
  height = 232,
}: {
  dates: string[];
  strategy: number[];
  benchmark: number[];
  height?: number;
}) {
  const option = useMemo<EChartsCoreOption>(() => {
    const series: Record<string, unknown>[] = [
      {
        name: "策略",
        type: "line",
        data: strategy,
        showSymbol: false,
        lineStyle: { width: 2, color: COLOR_ACCENT },
        itemStyle: { color: COLOR_ACCENT },
        z: 3,
      },
    ];
    if (benchmark.length > 0) {
      series.push({
        name: "沪深300",
        type: "line",
        data: benchmark,
        showSymbol: false,
        lineStyle: { width: 1.4, color: COLOR_BENCH, type: "dashed" },
        itemStyle: { color: COLOR_BENCH },
        z: 2,
      });
    }

    return {
      animationDuration: 300,
      grid: { left: 52, right: 12, top: 16, bottom: 26 },
      tooltip: {
        trigger: "axis",
        valueFormatter: (value: unknown) => pct(Number(value), 2, true),
        backgroundColor: "rgba(31,36,42,0.92)",
        borderWidth: 0,
        textStyle: { color: "#F2F4F6", fontSize: 11 },
      },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: false,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: COLOR_MUTED,
          fontSize: 10,
          interval: axisLabelInterval(dates.length),
          showMinLabel: true,
          showMaxLabel: true,
          formatter: (value: string) => value.slice(0, 7),
        },
      },
      yAxis: {
        type: "value",
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: COLOR_GRID, type: "dashed" } },
        axisLabel: {
          color: COLOR_MUTED,
          fontSize: 10,
          formatter: (value: number) => `${(value * 100).toFixed(0)}%`,
        },
      },
      series,
    };
  }, [dates, strategy, benchmark]);

  const ref = useChart(option);
  if (dates.length === 0) return <div className="chart-empty">暂无净值数据</div>;
  return <div ref={ref} className="chart" style={{ height }} />;
}

export function DrawdownChart({
  dates,
  values,
  height = 232,
}: {
  dates: string[];
  values: number[];
  height?: number;
}) {
  const option = useMemo<EChartsCoreOption>(
    () => ({
      animationDuration: 300,
      grid: { left: 52, right: 12, top: 16, bottom: 26 },
      tooltip: {
        trigger: "axis",
        valueFormatter: (value: unknown) => pct(Number(value), 2),
        backgroundColor: "rgba(31,36,42,0.92)",
        borderWidth: 0,
        textStyle: { color: "#F2F4F6", fontSize: 11 },
      },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: false,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: COLOR_MUTED,
          fontSize: 10,
          interval: axisLabelInterval(dates.length),
          showMinLabel: true,
          showMaxLabel: true,
          formatter: (value: string) => value.slice(0, 7),
        },
      },
      yAxis: {
        type: "value",
        max: 0,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: COLOR_GRID, type: "dashed" } },
        axisLabel: {
          color: COLOR_MUTED,
          fontSize: 10,
          formatter: (value: number) => `${(value * 100).toFixed(0)}%`,
        },
      },
      series: [
        {
          name: "回撤",
          type: "line",
          data: values,
          showSymbol: false,
          lineStyle: { width: 1.5, color: COLOR_UP },
          itemStyle: { color: COLOR_UP },
          areaStyle: { color: "rgba(192,57,43,0.10)" },
        },
      ],
    }),
    [dates, values],
  );

  const ref = useChart(option);
  if (dates.length === 0) return <div className="chart-empty">暂无回撤数据</div>;
  return <div ref={ref} className="chart" style={{ height }} />;
}

export interface DonutItem {
  code: string;
  name: string;
  weight: number;
}

export function DonutChart({ items }: { items: DonutItem[] }) {
  const option = useMemo<EChartsCoreOption>(
    () => ({
      animationDuration: 300,
      tooltip: {
        trigger: "item",
        valueFormatter: (value: unknown) => `${Number(value).toFixed(1)}%`,
        backgroundColor: "rgba(31,36,42,0.92)",
        borderWidth: 0,
        textStyle: { color: "#F2F4F6", fontSize: 11 },
      },
      series: [
        {
          type: "pie",
          radius: ["62%", "84%"],
          center: ["50%", "50%"],
          avoidLabelOverlap: true,
          label: { show: false },
          labelLine: { show: false },
          itemStyle: { borderColor: "#fff", borderWidth: 2 },
          data: items.map((item, i) => ({
            name: item.name,
            value: Number((item.weight * 100).toFixed(2)),
            itemStyle: { color: colorOf(item.code, i) },
          })),
        },
      ],
    }),
    [items],
  );

  const ref = useChart(option);
  if (items.length === 0) return <div className="chart-empty">暂无目标权重</div>;

  return (
    <div className="donut-row">
      <div className="donut-chart">
        <div ref={ref} style={{ width: "100%", height: "100%" }} />
        <div className="donut-center">
          <b>合计</b>
          <span>100%</span>
        </div>
      </div>
      <ul className="legend">
        {items.map((item, i) => (
          <li key={item.code}>
            <i className="dot" style={{ background: colorOf(item.code, i) }} />
            <span className="legend-name">{item.name}</span>
            <span className="legend-num">{(item.weight * 100).toFixed(1)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
