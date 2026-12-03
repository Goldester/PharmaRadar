import { useEffect, useRef, useState } from "react"
import { Focus, Waypoints, ZoomIn, ZoomOut } from "lucide-react"
import { number, str } from "./shared"
import { features } from "./features"

export type Split = {
  bit: number
  feature: string
  threshold: number
  value: number | null
  go_right: boolean
  missing_route: string | null
}
export type TreeTrace = { index: number; leaf: number; scale: number; splits: Split[]; leaves: number[] }
export type Node = {
  index: number
  x: number
  y: number
  active: boolean
  split?: Split
  remaining: number
  parent?: Node
}
const row = 86,
  width = 242,
  height = 48
export const compact = (v: number | null) =>
  v == null ? "Пропуск" : v !== 0 && (Math.abs(v) < 0.00001 || Math.abs(v) >= 1e8) ? v.toExponential(3) : number(v)
const name = (field: string) => features[field] || field
const fitText = (s: string) => (s.length > 26 ? s.slice(0, 24) + "…" : s)

// The server supplies the observed decisions. Only project them onto the
// symmetric binary tree for rendering. No score is calculated in the client.
function layout(t: TreeTrace, complete: boolean) {
  const nodes: Node[] = []
  const depth = t.splits.length
  function visit(level: number, index: number, active: boolean, parent?: Node) {
    const remaining = depth - level
    const fullX = width * (index + 0.5) * 2 ** remaining - (width * t.leaves.length) / 2
    const x = complete ? fullX : active ? 0 : index % 2 ? width : -width
    const split = t.splits[level]
    const node = { index, x, y: row * level, active, split, remaining, parent }
    nodes.push(node)
    if (split && (active || complete)) {
      visit(level + 1, index * 2, active && !split.go_right, node)
      visit(level + 1, index * 2 + 1, active && split.go_right, node)
    }
  }
  visit(0, 0, true)
  return nodes
}

type View = { scale: number; x: number; y: number }
export function DecisionTree({ tree, onFeature }: { tree: TreeTrace; onFeature: (s: string) => void }) {
  const [complete, setComplete] = useState(false)
  const [bounds, setBounds] = useState({ w: 800, h: 460 })
  const [view, setView] = useState<View>()
  const ref = useRef<SVGSVGElement>(null)
  const drag = useRef<{ x: number; y: number; id: number; view: View } | undefined>(undefined)
  const [hover, setHover] = useState<Node>()
  useEffect(() => {
    const el = ref.current!
    const observer = new ResizeObserver(() => setBounds({ w: el.clientWidth, h: el.clientHeight }))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  const { w, h } = bounds
  const usedWidth = width * (complete ? tree.leaves.length : 3)
  const usedHeight = tree.splits.length * row + height
  const fit = Math.min(1.12, (w - 20) / usedWidth, (h - 20) / usedHeight)
  // All leaves share the last row. Compress horizontally at overview scale
  // without reducing the entire tree to a short, unreadable horizontal strip.
  const yScale = (s: number) => (complete ? Math.max(s, Math.min(1, (h - 20) / usedHeight)) : s)
  const v = view || { scale: fit, x: w / 2, y: h / 2 - (yScale(fit) * (usedHeight - height)) / 2 }
  const stretch = yScale(v.scale) / v.scale
  const nodeSize = (n: Node) => Math.min(stretch, 2 ** n.remaining)
  const reset = () => setView(undefined)
  const zoom = (delta: number, x = w / 2, y = h / 2) => {
    const s = Math.min(4, Math.max(fit / 2, v.scale * delta))
    setView({ scale: s, x: x + ((v.x - x) * s) / v.scale, y: y + ((v.y - y) * yScale(s)) / yScale(v.scale) })
  }
  useEffect(() => {
    const el = ref.current!
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const r = el.getBoundingClientRect()
      zoom(e.deltaY < 0 ? 1.25 : 0.8, e.clientX - r.x, e.clientY - r.y)
    }
    el.addEventListener("wheel", wheel, { passive: false })
    return () => el.removeEventListener("wheel", wheel)
  })
  const nodes = layout(tree, complete)
  function activate(n: Node) {
    if (!complete && !n.active && n.remaining) {
      const x = width * (n.index + 0.5) * 2 ** n.remaining - (width * tree.leaves.length) / 2
      setComplete(true)
      setView({ scale: 1, x: w / 2 - x, y: h / 4 - n.y })
      setHover(undefined)
    } else {
      if (complete && v.scale < 0.55) setView({ scale: 1, x: w / 2 - n.x, y: h / 2 - n.y })
      setHover(n)
    }
  }
  function text(n: Node): string[] {
    if (!n.split) return ["Лист № " + n.index, compact(tree.leaves[n.index])]
    if (!complete && !n.active) return ["Другая ветвь", "Листьев · " + number(2 ** n.remaining)]
    const s = n.split
    const left = n.active
      ? s.value == null
        ? "Пропуск · порог "
        : compact(s.value) + (s.go_right ? " > " : " ≤ ")
      : "Порог "
    return [name(s.feature), left + compact(s.threshold)]
  }
  const edge = (n: Node) => (n.parent?.split?.value == null && n.active ? "пропуск" : n.index % 2 ? ">" : "≤")
  return (
    <>
      <div className="between flex-wrap my-2">
        <button
          className="btn"
          aria-pressed={complete}
          onClick={() => {
            setComplete(!complete)
            reset()
            setHover(undefined)
          }}
        >
          <Waypoints size={16} />
          {complete ? "Только путь" : "Все ветви"}
        </button>
        <div className="row gap-1">
          <button className="icon" title="Уменьшить" aria-label="Уменьшить" onClick={() => zoom(0.75)}>
            <ZoomOut size={17} />
          </button>
          <span className="caption w-12 text-center tabular-nums" aria-label="Масштаб">
            {Math.round(v.scale * 100)}%
          </span>
          <button className="icon" title="Увеличить" aria-label="Увеличить" onClick={() => zoom(1.33)}>
            <ZoomIn size={17} />
          </button>
          <button className="icon" title="Вписать в окно" aria-label="Вписать в окно" onClick={reset}>
            <Focus size={17} />
          </button>
        </div>
      </div>
      <svg
        className="decision"
        ref={ref}
        tabIndex={0}
        role="group"
        aria-label={"Дерево " + tree.index + " · путь к листу " + tree.leaf}
        onPointerDown={(e) => {
          if (!e.isPrimary || e.button !== 0) return
          drag.current = { x: e.clientX, y: e.clientY, id: e.pointerId, view: v }
        }}
        onPointerMove={(e) => {
          const start = drag.current
          if (!start || start.id !== e.pointerId) return
          const dx = e.clientX - start.x,
            dy = e.clientY - start.y
          if (Math.abs(dx) + Math.abs(dy) > 4 || ref.current?.hasPointerCapture(e.pointerId)) {
            ref.current?.setPointerCapture(e.pointerId)
            setView({ ...start.view, x: start.view.x + dx, y: start.view.y + dy })
          }
        }}
        onPointerUp={() => {
          drag.current = undefined
        }}
        onPointerCancel={() => {
          drag.current = undefined
        }}
        onPointerLeave={(e) => {
          if (!ref.current?.hasPointerCapture(e.pointerId)) drag.current = undefined
        }}
        onKeyDown={(e) => {
          if (e.key === "+" || e.key === "=") zoom(1.33)
          else if (e.key === "-") zoom(0.75)
          else if (e.key === "0") reset()
          else if (e.key.startsWith("Arrow"))
            setView({
              ...v,
              x: v.x + (e.key === "ArrowLeft" ? 50 : e.key === "ArrowRight" ? -50 : 0),
              y: v.y + (e.key === "ArrowUp" ? 50 : e.key === "ArrowDown" ? -50 : 0),
            })
          else return
          e.preventDefault()
        }}
      >
        <g transform={"translate(" + v.x + " " + v.y + ") scale(" + v.scale + ")"}>
          {[...nodes]
            .sort((a, b) => Number(a.active) - Number(b.active))
            .map(
              (n) =>
                n.parent && (
                  <g key={n.y + "-" + n.index}>
                    <path
                      d={
                        "M" +
                        n.parent.x +
                        " " +
                        (n.parent.y * stretch + (height * nodeSize(n.parent)) / 2) +
                        " V" +
                        (n.y - row / 2) * stretch +
                        " H" +
                        n.x +
                        " V" +
                        (n.y * stretch - (height * nodeSize(n)) / 2)
                      }
                      stroke={n.active ? "var(--blue)" : "var(--outline)"}
                      vectorEffect="non-scaling-stroke"
                      strokeWidth={n.active ? 2 : 1}
                      fill="none"
                    />
                    {nodeSize(n) * v.scale >= 0.4 && (
                      <text
                        x={n.x + 8 * stretch}
                        y={n.y * stretch - (height * nodeSize(n)) / 2 - 6 * stretch}
                        fontSize={15 * stretch}
                        fill={n.active ? "var(--blue)" : "var(--muted)"}
                        fontWeight={550}
                      >
                        {edge(n)}
                      </text>
                    )}
                  </g>
                ),
            )}
          {nodes.map((n) => {
            const lines = text(n)
            const active = n.active
            return (
              <g
                data-route={active ? "path" : "other"}
                data-leaf={!n.remaining ? n.index : undefined}
                key={n.y + "-" + n.index}
                transform={"translate(" + n.x + " " + n.y * stretch + ") scale(" + nodeSize(n) + ")"}
                className="cursor-pointer"
                onClick={() => activate(n)}
              >
                <title>{lines.join(" · ")}</title>
                <rect
                  x={-114}
                  width={228}
                  y={-height / 2}
                  height={height}
                  rx={9}
                  stroke={active ? "var(--blue)" : "var(--outline)"}
                  fill={active && !n.remaining ? "var(--blue)" : active ? "var(--hover)" : "var(--page)"}
                  strokeWidth={active ? 2 : 1}
                  vectorEffect="non-scaling-stroke"
                />
                {nodeSize(n) * v.scale >= 0.45 &&
                  lines.map((line, i) => (
                    <text
                      key={i}
                      textAnchor="middle"
                      y={5 + 17 * (i - (lines.length - 1) / 2)}
                      fontSize={i ? 14 : 15}
                      fontWeight={i ? 400 : 600}
                      fill={active && !n.remaining ? "var(--page)" : active ? "var(--text)" : "var(--muted)"}
                    >
                      {fitText(line)}
                    </text>
                  ))}
              </g>
            )
          })}
        </g>
      </svg>
      {hover && (
        <div className="notice mt-2 flex-wrap">
          <strong>{hover.split ? name(hover.split.feature) : "Лист № " + hover.index}</strong>
          {hover.split ? (
            <>
              <span>
                Порог · {hover.split.threshold}
                {hover.active ? " · Значение · " + str(hover.split.value, "пропуск") : ""}
              </span>
              <button className="inline-link" onClick={() => onFeature(hover.split!.feature)}>
                Источники признака
              </button>
            </>
          ) : (
            <span>Значение · {tree.leaves[hover.index]}</span>
          )}
          <span className="caption">{hover.active ? "На пути молекулы" : "Другая ветвь"}</span>
        </div>
      )}
      <p className="caption mt-2">
        Синий цвет показывает фактический путь. В узлах числа округлены, в таблице ниже даны точные значения. Нажми
        на узел, чтобы рассмотреть его. Перемещение — перетаскиванием или стрелками, масштаб — Ctrl + колесо или
        клавишами + и −.
      </p>
    </>
  )
}
