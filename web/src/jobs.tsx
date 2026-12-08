import { createContext, useContext, useState, useEffect, useRef, type ReactNode } from "react"
import { LoaderCircle, Download, Square, Check } from "lucide-react"
import { api, request, Problem, Dialog, number } from "./shared"
import type { Obj } from "./types"
import { Tree } from "./evidence"
export interface Job {
  id: string
  status: "queued" | "running" | "failed" | "cancelled" | "done"
  progress: string
  partial?: Obj
  result: Obj
  error: string
}
interface Task {
  job?: Job
  href: string
  title: string
  started: number
  error?: string
  upload?: XMLHttpRequest
  bytes?: number
  size?: number
}
type Tasks = Record<string, Task>
type Begin = (slot: string, title: string, url: string, body?: unknown) => void
const Jobs = createContext<{
  tasks: Tasks
  start: Begin
  stop: (slot: string) => void
  resume: (slot: string) => void
}>({ tasks: {}, start() {}, stop() {}, resume() {} })
function busy(task?: Task) {
  return !!task && !task.error && (!task.job || task.job.status === "queued" || task.job.status === "running")
}
export function Running() {
  const { tasks } = useContext(Jobs)
  const [show, set] = useState(false)
  const tasksRunning = Object.values(tasks).filter(busy)
  if (!tasksRunning.length && !show) return null
  return (
    <>
      <button className="btn" aria-label="Задания" onClick={() => set(true)}>
        <LoaderCircle className="motion-safe:animate-spin" size={15} />
        <span className="desktop">В работе</span> {tasksRunning.length}
      </button>
      {show && (
        <Dialog title="Задания" close={() => set(false)} wide>
          {Object.entries(tasks)
            .sort(([, a], [, b]) => b.started - a.started)
            .map(([slot, t]) => (
              <div key={slot}>
                <TaskRow slot={slot} />
                <a href={t.href} className="inline-link" onClick={() => set(false)}>
                  К разделу
                </a>
              </div>
            ))}
        </Dialog>
      )}
    </>
  )
}
function TaskRow({ slot }: { slot: string }) {
  return <Progress state={useJob(slot)} />
}
export function JobManager({ changed, children }: { changed: () => void; children: ReactNode }) {
  const [tasks, set] = useState<Tasks>({})
  const reload = useRef(changed)
  reload.current = changed
  function patch(slot: string, fields: Partial<Task>) {
    set((old) => ({ ...old, [slot]: { ...old[slot], ...fields } }))
  }
  function accept(slot: string, job: Job) {
    patch(slot, { job, error: undefined })
    if (job.status === "done" && (slot === "packages" || slot === "engine" || slot.startsWith("source:")))
      reload.current()
  }
  const start: Begin = (slot, title, url, body) => {
    if (busy(tasks[slot])) return
    set((old) => ({ ...old, [slot]: { title, started: Date.now(), href: location.hash || "#radar" } }))
    if (body instanceof File) {
      const upload = new XMLHttpRequest()
      upload.open("POST", api + url)
      upload.setRequestHeader("X-PharmaRadar", "1")
      upload.setRequestHeader("Content-Type", "application/octet-stream")
      upload.responseType = "json"
      patch(slot, { upload, bytes: 0, size: body.size })
      upload.upload.onprogress = (e) => patch(slot, { bytes: e.loaded })
      upload.onerror = () => patch(slot, { error: "Передача файла прервалась.", upload: undefined })
      upload.onabort = () => patch(slot, { error: "Передача файла отменена.", upload: undefined })
      upload.onload = () => {
        patch(slot, { upload: undefined })
        if (upload.status < 300 && upload.response?.id) accept(slot, upload.response)
        else
          patch(slot, {
            error: upload.response?.detail || "Не удалось импортировать файл (" + upload.status + ").",
          })
      }
      upload.send(body)
      return
    }
    request<Job>(url, "POST", body).then(
      (job) => accept(slot, job),
      (err) => patch(slot, { error: err.message }),
    )
  }
  useEffect(() => {
    const timers: ReturnType<typeof setTimeout>[] = []
    let disposed = false
    function poll(slot: string, id: string) {
      timers.push(
        setTimeout(async () => {
          try {
            const job = await request<Job>("jobs/" + id)
            if (disposed) return
            accept(slot, job)
            if (job.status === "queued" || job.status === "running") poll(slot, id)
          } catch (err) {
            if (!disposed) patch(slot, { error: (err as Error).message })
          }
        }, 1200),
      )
    }
    Object.entries(tasks).forEach(([slot, t]) => {
      if (t.job && busy(t)) poll(slot, t.job.id)
    })
    return () => {
      disposed = true
      timers.forEach(clearTimeout)
    }
  }, [
    Object.values(tasks)
      .filter((t) => busy(t) && t.job)
      .map((t) => t.job!.id)
      .join(","),
  ])
  const stop = (slot: string) => {
    if (tasks[slot].upload) {
      tasks[slot].upload!.abort()
      return
    }
    request("jobs/" + tasks[slot].job!.id, "DELETE").catch((err) => patch(slot, { error: err.message }))
  }
  return (
    <Jobs.Provider value={{ tasks, start, stop, resume: (slot) => patch(slot, { error: undefined }) }}>
      {children}
    </Jobs.Provider>
  )
}
export function useJob(slot: string) {
  const { tasks, start, stop, resume } = useContext(Jobs)
  const task = tasks[slot],
    job = task?.job
  const submit = (title: string, body: Obj) => start(slot, title, "jobs", body)
  return {
    submit,
    start: (title: string, url: string, body?: unknown) => start(slot, title, url, body),
    busy: busy(task),
    task,
    job,
    stop: () => stop(slot),
    resume: () => resume(slot),
  }
}
export async function original(id: string) {
  const r = await fetch(api + "jobs/" + id + "/result", { redirect: "error" })
  if (!r.ok) throw new Error("Файл результата недоступен. Повтори задание.")
  return r.text()
}
export function Progress({
  state,
  children,
}: {
  state: ReturnType<typeof useJob>
  children?: (result: Obj, id: string) => ReactNode
}) {
  const { task, job } = state
  if (!task) return null
  if (task.error)
    return (
      <Problem retry={job ? state.resume : undefined}>
        {task.title} · {task.error}
      </Problem>
    )
  if (!job || state.busy)
    return (
      <div className="notice my-4" role="status">
        <LoaderCircle className="motion-safe:animate-spin" size={17} />
        <div className="flex-1 min-w-0">
          <strong>{task.title}</strong>
          <div className="caption">
            {job?.progress ||
              (task.upload
                ? "Передано " + number(task.bytes) + " из " + number(task.size) + " байт"
                : "Отправляю запрос…")}{" "}
            · {Math.floor((Date.now() - task.started) / 1000)} с
          </div>
          {task.upload && <progress value={task.bytes} max={task.size} aria-label="Передано" className="w-full" />}
          {Object.entries(job?.partial || {}).map(([key,value])=><details key={key} className="mt-2">
            <summary>{key}</summary><Tree value={value}/>
          </details>)}
        </div>
        {(job || (task.upload && task.bytes !== task.size)) && (
          <button className="btn" onClick={state.stop}>
            <Square size={14} />
            Отменить
          </button>
        )}
      </div>
    )
  if (job.status === "failed")
    return (
      <Problem>
        <div>
          {task.title} · {job.error || "Сервер не вернул результат."}
          {Object.entries(job.partial || {}).map(([key,value])=><details key={key} className="mt-2">
            <summary>{key}</summary><Tree value={value}/>
          </details>)}
        </div>
      </Problem>
    )
  if (job.status === "cancelled") return <p className="muted my-3">Задание отменено · {task.title}</p>
  return (
    <div className="mt-5">
      <div className="between mb-4">
        <h3 className="row break-all">
          <Check size={17} />
          {task.title}
        </h3>
        {job.result && (
          <a
            download={"pharmaradar-" + job.id + ".json"}
            className="btn"
            href={api + "jobs/" + job.id + "/result"}
          >
            <Download size={15} /> JSON
          </a>
        )}
      </div>
      {children?.(job.result, job.id)}
    </div>
  )
}
