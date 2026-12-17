import { useEffect, useRef, useState } from 'react'
import { MoveUpRight, PenLine, Redo2, Square, Trash2, Type, Undo2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'

// The drawing editor (docs/attachments.md 5): pen, box, arrow and text in four colours over an
// image, with undo, redo and clear. Shapes live in the image's own pixels, so Done exports a PNG
// at the original resolution.

export type Tool = 'pen' | 'box' | 'arrow' | 'text'
type Pt = { x: number; y: number }
export type Shape =
  | { tool: 'pen'; color: string; points: Pt[] }
  | { tool: 'box' | 'arrow'; color: string; from: Pt; to: Pt }
  | { tool: 'text'; color: string; at: Pt; text: string }

const COLORS = [
  { name: 'Red', value: '#e5484d' },
  { name: 'Yellow', value: '#f5c518' },
  { name: 'Blue', value: '#3b82f6' },
  { name: 'Black', value: '#111111' },
]

const TOOLS: { tool: Tool; label: string; icon: typeof PenLine }[] = [
  { tool: 'pen', label: 'Pen', icon: PenLine },
  { tool: 'box', label: 'Box', icon: Square },
  { tool: 'arrow', label: 'Arrow', icon: MoveUpRight },
  { tool: 'text', label: 'Text', icon: Type },
]

function draw(ctx: CanvasRenderingContext2D, img: HTMLImageElement, shapes: Shape[]) {
  const w = img.naturalWidth
  const h = img.naturalHeight
  const lw = Math.max(2, Math.round(Math.max(w, h) / 320))
  ctx.clearRect(0, 0, w, h)
  ctx.drawImage(img, 0, 0)
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  for (const s of shapes) {
    ctx.strokeStyle = s.color
    ctx.fillStyle = s.color
    ctx.lineWidth = lw
    if (s.tool === 'pen') {
      ctx.beginPath()
      s.points.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)))
      ctx.stroke()
    } else if (s.tool === 'box' && 'from' in s) {
      ctx.strokeRect(Math.min(s.from.x, s.to.x), Math.min(s.from.y, s.to.y), Math.abs(s.to.x - s.from.x), Math.abs(s.to.y - s.from.y))
    } else if (s.tool === 'arrow' && 'from' in s) {
      const a = Math.atan2(s.to.y - s.from.y, s.to.x - s.from.x)
      const head = lw * 5
      ctx.beginPath()
      ctx.moveTo(s.from.x, s.from.y)
      ctx.lineTo(s.to.x, s.to.y)
      ctx.stroke()
      ctx.beginPath()
      ctx.moveTo(s.to.x, s.to.y)
      ctx.lineTo(s.to.x - head * Math.cos(a - Math.PI / 7), s.to.y - head * Math.sin(a - Math.PI / 7))
      ctx.lineTo(s.to.x - head * Math.cos(a + Math.PI / 7), s.to.y - head * Math.sin(a + Math.PI / 7))
      ctx.closePath()
      ctx.fill()
    } else if (s.tool === 'text') {
      const size = lw * 8
      ctx.font = `600 ${size}px ui-sans-serif, system-ui, sans-serif`
      ctx.textBaseline = 'top'
      // A light halo keeps text readable on any background.
      ctx.lineWidth = Math.max(2, size / 6)
      ctx.strokeStyle = s.color === '#111111' ? 'rgba(255,255,255,0.85)' : 'rgba(0,0,0,0.55)'
      ctx.strokeText(s.text, s.at.x, s.at.y)
      ctx.fillText(s.text, s.at.x, s.at.y)
    }
  }
}

export function AnnotateDialog({
  open,
  src,
  name,
  initial,
  onDone,
  onCancel,
}: {
  open: boolean
  src: string
  name: string
  initial: Shape[]
  onDone: (png: Blob, shapes: Shape[]) => void
  onCancel: () => void
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [img, setImg] = useState<HTMLImageElement | null>(null)
  const [tool, setTool] = useState<Tool>('pen')
  const [color, setColor] = useState(COLORS[0].value)
  const [shapes, setShapes] = useState<Shape[]>(initial)
  const [redo, setRedo] = useState<Shape[][]>([])
  const [past, setPast] = useState<Shape[][]>([])
  const [drag, setDrag] = useState<Shape | null>(null)
  const [typing, setTyping] = useState<{ at: Pt; css: Pt; text: string } | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    const i = new Image()
    i.onload = () => setImg(i)
    i.src = src
  }, [src])

  useEffect(() => {
    const c = canvas.current
    if (!c || !img) return
    c.width = img.naturalWidth
    c.height = img.naturalHeight
    draw(c.getContext('2d')!, img, drag ? [...shapes, drag] : shapes)
  }, [img, shapes, drag])

  const commit = (next: Shape[]) => {
    setPast((p) => [...p, shapes])
    setRedo([])
    setShapes(next)
  }

  /** Pointer position in the image's pixels, and in CSS pixels over the canvas. */
  const point = (e: { clientX: number; clientY: number }) => {
    const r = canvas.current!.getBoundingClientRect()
    const k = img ? img.naturalWidth / r.width : 1
    return { img: { x: (e.clientX - r.left) * k, y: (e.clientY - r.top) * k }, css: { x: e.clientX - r.left, y: e.clientY - r.top } }
  }

  const finishText = () => {
    if (typing?.text.trim()) commit([...shapes, { tool: 'text', color, at: typing.at, text: typing.text.trim() }])
    setTyping(null)
  }

  const done = () => {
    const c = canvas.current
    if (!c || !img) return
    setSaving(true)
    draw(c.getContext('2d')!, img, shapes)
    c.toBlob((b) => {
      setSaving(false)
      if (b) onDone(b, shapes)
    }, 'image/png')
  }

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onCancel()}>
      <DialogContent showCloseButton={false} className="flex max-h-[94vh] w-auto max-w-[min(1200px,96vw)] flex-col gap-3 p-3 sm:max-w-[min(1200px,96vw)]" data-testid="annotate-dialog">
        <DialogTitle className="sr-only">Draw on {name}</DialogTitle>
        <DialogDescription className="sr-only">Mark up the image before sending it. Done keeps the original and adds the marked-up copy.</DialogDescription>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg bg-subtle p-0.5" role="radiogroup" aria-label="Tool">
            {TOOLS.map((t) => (
              <button
                key={t.tool}
                type="button"
                role="radio"
                aria-checked={tool === t.tool}
                aria-label={t.label}
                title={t.label}
                onClick={() => setTool(t.tool)}
                className={cn('flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12px]', tool === t.tool ? 'bg-card font-medium shadow-xs' : 'text-muted-foreground hover:text-foreground')}
              >
                <t.icon className="size-3.5" />
                <span className="max-sm:hidden">{t.label}</span>
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1" role="radiogroup" aria-label="Colour">
            {COLORS.map((c) => (
              <button
                key={c.value}
                type="button"
                role="radio"
                aria-checked={color === c.value}
                aria-label={c.name}
                title={c.name}
                onClick={() => setColor(c.value)}
                className={cn('size-6 rounded-full border-2 transition-transform', color === c.value ? 'scale-110 border-foreground' : 'border-transparent hover:scale-105')}
                style={{ background: c.value, boxShadow: 'inset 0 0 0 1px rgb(0 0 0 / 0.15)' }}
              />
            ))}
          </div>
          <div className="flex items-center gap-0.5">
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Undo"
              title="Undo"
              disabled={!past.length}
              onClick={() => {
                setRedo((r) => [...r, shapes])
                setShapes(past[past.length - 1])
                setPast((p) => p.slice(0, -1))
              }}
            >
              <Undo2 />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Redo"
              title="Redo"
              disabled={!redo.length}
              onClick={() => {
                setPast((p) => [...p, shapes])
                setShapes(redo[redo.length - 1])
                setRedo((r) => r.slice(0, -1))
              }}
            >
              <Redo2 />
            </Button>
            <Button variant="ghost" size="sm" disabled={!shapes.length} onClick={() => commit([])}>
              <Trash2 /> Clear
            </Button>
          </div>
          <span className="ml-auto max-w-[220px] truncate text-[12px] text-muted-foreground" title={name}>
            {name}
          </span>
        </div>

        <div className="relative flex min-h-0 flex-1 items-center justify-center overflow-auto rounded-lg bg-[repeating-conic-gradient(var(--subtle)_0%_25%,transparent_0%_50%)] bg-[length:16px_16px]">
          {!img && <div className="p-16 text-[12.5px] text-muted-foreground">Loading the image…</div>}
          <div className="relative">
            <canvas
              ref={canvas}
              className={cn('block max-h-[72vh] max-w-full touch-none select-none', tool === 'text' ? 'cursor-text' : 'cursor-crosshair', !img && 'hidden')}
              onPointerDown={(e) => {
                if (!img) return
                const p = point(e)
                if (tool === 'text') {
                  // Keep the click from moving focus off the text box it opens.
                  e.preventDefault()
                  if (typing) finishText()
                  setTyping({ at: p.img, css: p.css, text: '' })
                  return
                }
                e.currentTarget.setPointerCapture(e.pointerId)
                setDrag(tool === 'pen' ? { tool, color, points: [p.img] } : { tool, color, from: p.img, to: p.img })
              }}
              onPointerMove={(e) => {
                if (!drag) return
                const p = point(e).img
                setDrag(drag.tool === 'pen' ? { ...drag, points: [...drag.points, p] } : drag.tool === 'text' ? drag : { ...drag, to: p })
              }}
              onPointerUp={() => {
                if (!drag) return
                const tiny = drag.tool !== 'pen' && drag.tool !== 'text' && Math.hypot(drag.to.x - drag.from.x, drag.to.y - drag.from.y) < 4
                if (!tiny) commit([...shapes, drag])
                setDrag(null)
              }}
              data-testid="annotate-canvas"
            />
            {typing && (
              <input
                autoFocus
                ref={(el) => {
                  if (el) requestAnimationFrame(() => el.focus())
                }}
                value={typing.text}
                onChange={(e) => setTyping({ ...typing, text: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') finishText()
                  if (e.key === 'Escape') {
                    e.stopPropagation()
                    setTyping(null)
                  }
                }}
                onBlur={finishText}
                placeholder="Type, then Enter"
                className="absolute min-w-[140px] rounded border bg-panel/95 px-1.5 py-0.5 text-[13px] font-semibold shadow-sm outline-none"
                style={{ left: typing.css.x, top: typing.css.y, color }}
              />
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <span className="text-[11.5px] text-muted-foreground">The original is kept; the marked-up copy goes with it.</span>
          <div className="ml-auto flex gap-1.5">
            <Button variant="ghost" size="sm" onClick={onCancel}>
              Cancel
            </Button>
            <Button size="sm" disabled={!img || saving} onClick={done} data-testid="annotate-done">
              Done
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
