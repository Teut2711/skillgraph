/* Draws every <div class="chart" data-chart="{...}"> with ECharts, and draws it again when its data or the theme changes. */
(() => {
  const drawn = new Map() // element -> chart
  const sizes = new ResizeObserver(all => all.forEach(({ target }) => drawn.get(target)?.resize()))
  const dark = matchMedia("(prefers-color-scheme: dark)")
  const ink = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  const short = value => Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(value)

  /* Text is set as text: a note may hold anything. */
  const tip = (title, value, note) => {
    const box = document.createElement("div")
    for (const [tag, text] of [["div", title], ["strong", value], ["div", note]]) {
      box.appendChild(document.createElement(tag)).textContent = text
    }
    return box
  }

  const option = ({ kind, days, values, notes, unit }) => {
    const say = value => (value == null ? "nothing to count" : short(value) + unit)
    return {
      animation: !matchMedia("(prefers-reduced-motion: reduce)").matches,
      color: [ink("--accent")],
      textStyle: { fontFamily: "system-ui, 'Segoe UI', sans-serif" },
      grid: { left: 4, right: 14, top: 14, bottom: 4, containLabel: true },
      xAxis: {
        type: "category", data: days, boundaryGap: kind === "bar", axisTick: { show: false },
        axisLine: { lineStyle: { color: ink("--line") } },
        axisLabel: { color: ink("--dim"), hideOverlap: true, formatter: day => new Date(day + "T00:00").toLocaleDateString("en", { day: "numeric", month: "short" }) },
      },
      yAxis: {
        type: "value", min: 0, splitNumber: 3, axisLabel: { color: ink("--dim"), formatter: value => short(value) + unit },
        splitLine: { lineStyle: { color: ink("--line") } },
      },
      tooltip: {
        trigger: "axis", backgroundColor: ink("--side"), borderColor: ink("--line"), textStyle: { color: ink("--text") },
        axisPointer: { type: kind === "bar" ? "shadow" : "line", lineStyle: { color: ink("--dim") } },
        formatter: ([{ dataIndex }]) => tip(days[dataIndex], say(values[dataIndex]), notes[dataIndex]),
      },
      dataZoom: days.length > 14 ? [{ type: "inside" }] : [],
      series: [{
        type: kind, data: values, barMaxWidth: 24, itemStyle: { borderRadius: kind === "bar" ? [4, 4, 0, 0] : 0 },
        symbol: "circle", symbolSize: 8, lineStyle: { width: 2 }, areaStyle: kind === "line" ? { opacity: 0.1 } : undefined,
      }],
    }
  }

  const draw = element => {
    let chart = drawn.get(element)
    if (!chart) {
      chart = echarts.init(element)
      drawn.set(element, chart)
      sizes.observe(element)
    }
    chart.setOption(option(JSON.parse(element.dataset.chart)), true)
  }

  const sync = () => {
    for (const [element, chart] of drawn) {
      if (!element.isConnected) {
        chart.dispose()
        sizes.unobserve(element)
        drawn.delete(element)
      }
    }
    document.querySelectorAll(".chart[data-chart]").forEach(element => {
      if (element.dataset.chart === element.drawnFrom) return
      element.drawnFrom = element.dataset.chart
      draw(element)
    })
  }

  dark.addEventListener("change", () => drawn.forEach((_, element) => draw(element)))
  addEventListener("DOMContentLoaded", () => {
    new MutationObserver(sync).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-chart"] })
    sync()
  })
})()
