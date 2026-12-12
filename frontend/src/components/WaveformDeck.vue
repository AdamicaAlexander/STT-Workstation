<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, shallowRef, useTemplateRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { Pause, Play, RotateCcw, RotateCw, Volume1, Volume2, VolumeX } from 'lucide-vue-next'
import { useWorkstationStore } from '../stores/workstation'
import { formatRulerTickLabel, formatTimecode } from '../utils/formatters'
import BaseButton from './ui/BaseButton.vue'

const VOLUME_STORAGE_KEY = 'stt_workstation_volume_v1'

function loadStoredVolume(): number {
  try {
    const raw = window.localStorage.getItem(VOLUME_STORAGE_KEY)
    if (raw === null) return 100
    const parsed = Number(raw)
    if (Number.isFinite(parsed) && parsed >= 0 && parsed <= 100) {
      return Math.round(parsed / 5) * 5
    }
  } catch {
    // ignore
  }
  return 100
}

const store = useWorkstationStore()
const { confirmDialog, isAccountModalOpen, pauseAudioSignal, peaks, selectedSession } = storeToRefs(store)

const viewportRef = useTemplateRef<HTMLDivElement>('viewport')
const canvasRef = useTemplateRef<HTMLCanvasElement>('canvas')
const audioRef = useTemplateRef<HTMLAudioElement>('audio')

const isPlaying = shallowRef(false)
const currentTimeMs = shallowRef(0)
const durationMs = shallowRef(0)
const volumePct = shallowRef(loadStoredVolume())
const lastNonZeroVolumePct = shallowRef(volumePct.value > 0 ? volumePct.value : 100)
const playbackSpeed = shallowRef(1.0)
const zoomLevel = shallowRef(1.0)
const isDragging = shallowRef(false)

let wasPlayingBeforeDrag = false
let rafId: number | null = null
let resizeRafId: number | null = null
let resizeObserver: ResizeObserver | null = null

const audioSrc = computed(() => {
  const sel = selectedSession.value
  if (!sel) return ''
  if (sel.kind === 'local') return sel.objectUrl
  return `/api/v1/jobs/${encodeURIComponent(sel.id)}/audio`
})

const hasAudio = computed(() => Boolean(audioSrc.value))
const isLocalOpening = computed(() => selectedSession.value?.kind === 'local')
const hasWaveformPeaks = computed(() => selectedSession.value?.kind === 'remote' && peaks.value.length > 0)

const volumeTrackStyle = computed(() => ({
  '--slider-pct': `${volumePct.value}%`,
}))

const speedTrackStyle = computed(() => ({
  '--slider-pct': `${((playbackSpeed.value - 0.25) / (2.5 - 0.25)) * 100}%`,
}))

const zoomTrackStyle = computed(() => ({
  '--slider-pct': `${((zoomLevel.value - 1) / (12 - 1)) * 100}%`,
}))

function applyVolume(pct: number) {
  const clamped = Math.max(0, Math.min(100, Math.round(pct / 5) * 5))
  volumePct.value = clamped
  if (clamped > 0) {
    lastNonZeroVolumePct.value = clamped
  }
  if (audioRef.value) {
    audioRef.value.volume = clamped / 100
  }
  try {
    window.localStorage.setItem(VOLUME_STORAGE_KEY, String(clamped))
  } catch {
    // ignore
  }
}

function onVolumeInput(event: Event) {
  applyVolume(Number((event.target as HTMLInputElement).value))
}

function toggleMute() {
  if (volumePct.value > 0) {
    applyVolume(0)
  } else {
    applyVolume(lastNonZeroVolumePct.value || 100)
  }
}

function resetVolume() {
  applyVolume(100)
}

function chooseAdaptiveTickIntervalSec(durationSec: number, totalWidthPx: number): number {
  const minPxBetweenMajorTicks = 96
  const maxTicks = Math.max(2, Math.floor(totalWidthPx / minPxBetweenMajorTicks))
  const rawStep = durationSec / maxTicks
  const niceSteps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]
  for (const step of niceSteps) {
    if (step >= rawStep) return step
  }
  return Math.ceil(rawStep / 3600) * 3600
}

function drawWaveform() {
  const viewport = viewportRef.value
  const canvas = canvasRef.value
  if (!viewport || !canvas) return

  const viewportWidth = viewport.clientWidth || 1000
  const height = viewport.clientHeight || 132
  const totalWidth = Math.max(viewportWidth, Math.floor(viewportWidth * zoomLevel.value))

  const dpr = window.devicePixelRatio || 1
  canvas.width = Math.floor(totalWidth * dpr)
  canvas.height = Math.floor(height * dpr)
  canvas.style.width = `${totalWidth}px`
  canvas.style.height = `${height}px`

  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  // OLED true black background
  ctx.fillStyle = '#000000'
  ctx.fillRect(0, 0, totalWidth, height)

  const rulerHeight = 24
  const waveTop = rulerHeight
  const waveHeight = height - rulerHeight
  const midY = waveTop + waveHeight / 2

  // Ruler strip
  ctx.fillStyle = '#0c0c0c'
  ctx.fillRect(0, 0, totalWidth, rulerHeight)
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.08)'
  ctx.lineWidth = 1
  ctx.beginPath()
  ctx.moveTo(0, rulerHeight + 0.5)
  ctx.lineTo(totalWidth, rulerHeight + 0.5)
  ctx.stroke()

  if (hasAudio.value && durationMs.value > 0) {
    const durSec = Math.max(1, durationMs.value / 1000)
    const majorStepSec = chooseAdaptiveTickIntervalSec(durSec, totalWidth)
    const minorSubdivisions = majorStepSec >= 60 ? 6 : majorStepSec >= 10 ? 5 : 2
    const minorStepSec = majorStepSec / minorSubdivisions
    const includeHours = durSec >= 3600

    ctx.strokeStyle = 'rgba(255, 255, 255, 0.09)'
    for (let s = 0; s <= durSec; s += minorStepSec) {
      const x = (s / durSec) * totalWidth
      ctx.beginPath()
      ctx.moveTo(x, rulerHeight - 4)
      ctx.lineTo(x, rulerHeight)
      ctx.stroke()
    }

    ctx.fillStyle = '#7a7a7a'
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.18)'
    ctx.font = '10.5px "JetBrains Mono", ui-monospace, monospace'
    for (let s = 0; s <= durSec; s += majorStepSec) {
      const x = (s / durSec) * totalWidth
      ctx.beginPath()
      ctx.moveTo(x, rulerHeight - 8)
      ctx.lineTo(x, rulerHeight)
      ctx.stroke()
      const label = formatRulerTickLabel(s, includeHours)
      if (x + 52 < totalWidth) {
        ctx.fillText(label, x + 4, 15)
      }
    }
  }

  // Subtle center baseline
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.06)'
  ctx.beginPath()
  ctx.moveTo(0, midY)
  ctx.lineTo(totalWidth, midY)
  ctx.stroke()

  if (!hasWaveformPeaks.value) {
    if (hasAudio.value && durationMs.value > 0) {
      drawPlayhead(ctx, totalWidth, height)
    }
    return
  }

  const peakArr = peaks.value
  const barWidth = 2
  const barGap = 1
  const stepPx = barWidth + barGap
  const numBars = Math.floor(totalWidth / stepPx)
  const progressRatio = durationMs.value > 0 ? currentTimeMs.value / durationMs.value : 0
  const playheadX = progressRatio * totalWidth

  for (let i = 0; i < numBars; i++) {
    const peakIdx = Math.min(peakArr.length - 1, Math.floor((i / Math.max(1, numBars)) * peakArr.length))
    const amp = Math.max(0.03, peakArr[peakIdx] || 0.03)
    const barH = Math.max(2, amp * (waveHeight * 0.84))
    const x = i * stepPx
    const y = midY - barH / 2

    ctx.fillStyle = x <= playheadX ? 'hsl(220 50% 60%)' : '#343434'
    ctx.fillRect(x, y, barWidth, barH)
  }

  drawPlayhead(ctx, totalWidth, height)
}

function drawPlayhead(ctx: CanvasRenderingContext2D, totalWidth: number, height: number) {
  const ratio = durationMs.value > 0 ? currentTimeMs.value / durationMs.value : 0
  const playheadX = Math.max(0, Math.min(totalWidth, ratio * totalWidth))

  ctx.strokeStyle = 'hsl(360 50% 60%)'
  ctx.lineWidth = 1.5
  ctx.beginPath()
  ctx.moveTo(playheadX, 0)
  ctx.lineTo(playheadX, height)
  ctx.stroke()

  ctx.fillStyle = 'hsl(360 50% 60%)'
  ctx.beginPath()
  ctx.moveTo(playheadX - 4.5, 0)
  ctx.lineTo(playheadX + 4.5, 0)
  ctx.lineTo(playheadX, 6.5)
  ctx.closePath()
  ctx.fill()
}

function seekToMs(targetMs: number) {
  if (!hasAudio.value || durationMs.value <= 0) return
  const clamped = Math.max(0, Math.min(durationMs.value, targetMs))
  currentTimeMs.value = clamped
  if (audioRef.value) {
    audioRef.value.currentTime = clamped / 1000
  }
  drawWaveform()
}

function skipSeconds(deltaSec: number) {
  seekToMs(currentTimeMs.value + deltaSec * 1000)
}

function togglePlayPause() {
  const audio = audioRef.value
  if (!audio || !hasAudio.value) return
  if (audio.paused) {
    audio.volume = volumePct.value / 100
    audio.playbackRate = playbackSpeed.value
    void audio.play().catch(() => {})
  } else {
    audio.pause()
  }
}

function pauseAudio() {
  wasPlayingBeforeDrag = false
  const audio = audioRef.value
  if (audio && !audio.paused) {
    audio.pause()
  }
  isPlaying.value = false
}

function scrubFromPointer(event: PointerEvent) {
  const canvas = canvasRef.value
  if (!canvas || !hasAudio.value || durationMs.value <= 0) return
  const rect = canvas.getBoundingClientRect()
  const relX = event.clientX - rect.left
  const ratio = Math.max(0, Math.min(1, relX / Math.max(1, rect.width)))
  seekToMs(ratio * durationMs.value)
}

function onPointerDown(event: PointerEvent) {
  if (!hasAudio.value || durationMs.value <= 0) return
  const audio = audioRef.value
  wasPlayingBeforeDrag = Boolean(audio && !audio.paused)
  isDragging.value = true
  if (wasPlayingBeforeDrag && audio) {
    audio.pause()
  }
  canvasRef.value?.setPointerCapture(event.pointerId)
  scrubFromPointer(event)
}

function onPointerMove(event: PointerEvent) {
  if (!isDragging.value) return
  scrubFromPointer(event)
}

function finishDragScrub(event?: PointerEvent) {
  if (!isDragging.value) return
  isDragging.value = false
  if (event) {
    try {
      canvasRef.value?.releasePointerCapture(event.pointerId)
    } catch {
      // ignore
    }
  }
  if (wasPlayingBeforeDrag) {
    wasPlayingBeforeDrag = false
    const audio = audioRef.value
    if (audio && hasAudio.value) {
      audio.volume = volumePct.value / 100
      audio.playbackRate = playbackSpeed.value
      void audio.play().catch(() => {
        isPlaying.value = false
      })
    }
  }
}

function onSpeedInput(event: Event) {
  const val = Number((event.target as HTMLInputElement).value)
  playbackSpeed.value = val
  if (audioRef.value) {
    audioRef.value.playbackRate = val
  }
}

function resetSpeed() {
  playbackSpeed.value = 1.0
  if (audioRef.value) {
    audioRef.value.playbackRate = 1.0
  }
}

function onZoomInput(event: Event) {
  zoomLevel.value = Number((event.target as HTMLInputElement).value)
  drawWaveform()
}

function resetZoom() {
  zoomLevel.value = 1.0
  drawWaveform()
}

function stopRafLoop() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId)
    rafId = null
  }
}

function startRafLoop() {
  stopRafLoop()
  const tick = () => {
    const audio = audioRef.value
    if (audio && !audio.paused) {
      currentTimeMs.value = Math.round(audio.currentTime * 1000)
      drawWaveform()
      rafId = requestAnimationFrame(tick)
    } else {
      rafId = null
    }
  }
  rafId = requestAnimationFrame(tick)
}

function onAudioPlay() {
  isPlaying.value = true
  startRafLoop()
}

function onAudioPause() {
  stopRafLoop()
  if (!isDragging.value) {
    isPlaying.value = false
  }
  if (audioRef.value && !isDragging.value) {
    currentTimeMs.value = Math.round(audioRef.value.currentTime * 1000)
  }
  drawWaveform()
}

function onAudioEnded() {
  wasPlayingBeforeDrag = false
  isDragging.value = false
  isPlaying.value = false
  stopRafLoop()
  drawWaveform()
}

function onAudioLoadedMetadata() {
  const audio = audioRef.value
  if (audio && Number.isFinite(audio.duration) && audio.duration > 0) {
    durationMs.value = Math.round(audio.duration * 1000)
  }
  if (audio) {
    audio.volume = volumePct.value / 100
    audio.playbackRate = playbackSpeed.value
  }
  drawWaveform()
}

function onGlobalKeyDown(event: KeyboardEvent) {
  if (event.code !== 'Space') return
  if (isAccountModalOpen.value || confirmDialog.value) return
  const target = event.target as HTMLElement | null
  if (
    target &&
    (target.tagName === 'INPUT' ||
      target.tagName === 'TEXTAREA' ||
      target.tagName === 'SELECT' ||
      target.isContentEditable ||
      Boolean(target.closest('button, a, [role="button"], [role="option"]')))
  ) {
    return
  }
  if (!hasAudio.value) return
  event.preventDefault()
  togglePlayPause()
}

// Reset playback state when switching sessions
watch(
  () => selectedSession.value?.id ?? null,
  () => {
    pauseAudio()
    currentTimeMs.value = 0
    isPlaying.value = false
    const sel = selectedSession.value
    if (!sel) {
      durationMs.value = 0
    } else if (sel.kind === 'remote') {
      durationMs.value = sel.job.duration_ms || 0
    } else {
      durationMs.value = sel.durationMs || 0
    }
    drawWaveform()
  },
  { immediate: true },
)

watch(peaks, () => {
  drawWaveform()
})

watch(pauseAudioSignal, () => {
  pauseAudio()
})

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeyDown)
  if (audioRef.value) {
    audioRef.value.volume = volumePct.value / 100
  }
  if (viewportRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      if (resizeRafId !== null) return
      resizeRafId = requestAnimationFrame(() => {
        resizeRafId = null
        drawWaveform()
      })
    })
    resizeObserver.observe(viewportRef.value)
  }
  drawWaveform()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeyDown)
  stopRafLoop()
  if (resizeRafId !== null) {
    cancelAnimationFrame(resizeRafId)
    resizeRafId = null
  }
  resizeObserver?.disconnect()
})
</script>

<template>
  <section class="waveform-deck" aria-label="Audio player and waveform">
    <div ref="viewport" class="waveform-viewport">
      <canvas
        ref="canvas"
        class="waveform-canvas"
        :class="{ 'waveform-canvas--interactive': hasAudio }"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="finishDragScrub"
        @pointercancel="finishDragScrub()"
      />

      <div v-if="!hasAudio" class="waveform-overlay-hint">
        Open an audio file to inspect or play it here.
      </div>
      <div v-else-if="isLocalOpening" class="waveform-overlay-hint">
        Generating waveform...
      </div>
    </div>

    <div class="transport-bar">
      <!-- Left: Play/Pause, +-5s, and Volume (5% steps) -->
      <div class="transport-group">
        <BaseButton
          :variant="isPlaying ? 'attention' : 'blue-soft'"
          size="md"
          :disabled="!hasAudio"
          title="Play or pause (Space)"
          class="play-btn"
          @click="togglePlayPause"
        >
          <Pause v-if="isPlaying" :size="14" :stroke-width="2" />
          <Play v-else :size="14" :stroke-width="2" />
          <span>{{ isPlaying ? 'Pause' : 'Play' }}</span>
        </BaseButton>

        <BaseButton
          variant="ghost"
          size="sm"
          icon-only
          :disabled="!hasAudio"
          title="Jump back 5 seconds"
          aria-label="Jump back 5 seconds"
          @click="skipSeconds(-5)"
        >
          <RotateCcw :size="14" :stroke-width="1.75" />
        </BaseButton>

        <BaseButton
          variant="ghost"
          size="sm"
          icon-only
          :disabled="!hasAudio"
          title="Jump forward 5 seconds"
          aria-label="Jump forward 5 seconds"
          @click="skipSeconds(5)"
        >
          <RotateCw :size="14" :stroke-width="1.75" />
        </BaseButton>

        <div class="transport-divider" aria-hidden="true" />

        <div class="slider-group">
          <BaseButton
            variant="ghost"
            size="sm"
            icon-only
            :title="volumePct === 0 ? 'Unmute audio' : 'Mute audio'"
            :aria-label="volumePct === 0 ? 'Unmute audio' : 'Mute audio'"
            @click="toggleMute"
          >
            <VolumeX v-if="volumePct === 0" :size="15" :stroke-width="1.75" class="vol-muted-icon" />
            <Volume1 v-else-if="volumePct < 50" :size="15" :stroke-width="1.75" />
            <Volume2 v-else :size="15" :stroke-width="1.75" />
          </BaseButton>
          <input
            type="range"
            class="oled-slider slider-input"
            :style="volumeTrackStyle"
            min="0"
            max="100"
            step="5"
            :value="volumePct"
            aria-label="Audio volume"
            @input="onVolumeInput"
          />
          <button
            type="button"
            class="value-pill tabular-nums"
            :class="{ 'value-pill--modified': volumePct !== 100 }"
            title="Reset volume to 100%"
            @click="resetVolume"
          >
            {{ volumePct }}%
          </button>
        </div>
      </div>

      <!-- Center: Monospace Timecode -->
      <div class="timecode-readout tabular-nums">
        <span class="timecode-current" :class="{ 'timecode-current--active': hasAudio }">
          {{ formatTimecode(currentTimeMs) }}
        </span>
        <span class="timecode-sep">/</span>
        <span class="timecode-total">{{ formatTimecode(durationMs) }}</span>
      </div>

      <!-- Right: Speed & Zoom -->
      <div class="transport-group transport-group--sliders">
        <div class="slider-group">
          <span class="slider-label">Speed</span>
          <input
            type="range"
            class="oled-slider slider-input"
            :style="speedTrackStyle"
            min="0.25"
            max="2.5"
            step="0.25"
            :value="playbackSpeed"
            aria-label="Playback speed"
            @input="onSpeedInput"
          />
          <button
            type="button"
            class="value-pill tabular-nums"
            :class="{ 'value-pill--modified': playbackSpeed !== 1.0 }"
            title="Reset speed to 1.00x"
            @click="resetSpeed"
          >
            {{ playbackSpeed.toFixed(2) }}x
          </button>
        </div>

        <div class="transport-divider" aria-hidden="true" />

        <div class="slider-group">
          <span class="slider-label">Zoom</span>
          <input
            type="range"
            class="oled-slider slider-input"
            :style="zoomTrackStyle"
            min="1"
            max="12"
            step="0.5"
            :value="zoomLevel"
            :disabled="!hasWaveformPeaks"
            aria-label="Waveform zoom"
            @input="onZoomInput"
          />
          <button
            type="button"
            class="value-pill tabular-nums"
            :class="{ 'value-pill--modified': zoomLevel !== 1.0 }"
            :disabled="!hasWaveformPeaks"
            title="Reset zoom to 1.0x"
            @click="resetZoom"
          >
            {{ zoomLevel.toFixed(1) }}x
          </button>
        </div>
      </div>
    </div>

    <audio
      ref="audio"
      :src="audioSrc || undefined"
      preload="metadata"
      @play="onAudioPlay"
      @pause="onAudioPause"
      @ended="onAudioEnded"
      @loadedmetadata="onAudioLoadedMetadata"
    />
  </section>
</template>

<style scoped>
.waveform-deck {
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-canvas);
  border-bottom: 1px solid var(--border-subtle);
  user-select: none;
}

.waveform-viewport {
  position: relative;
  height: 132px;
  width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  background: var(--bg-canvas);
}

.waveform-canvas {
  display: block;
}

.waveform-canvas--interactive {
  cursor: pointer;
}

.waveform-overlay-hint {
  position: absolute;
  inset: 24px 0 0 0;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  font-size: 12px;
  color: var(--text-muted);
}

.transport-bar {
  height: 44px;
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: var(--bg-surface);
  border-top: 1px solid var(--border-subtle);
}

.transport-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.transport-group--sliders {
  gap: 10px;
}

.play-btn {
  width: 88px;
}

.vol-muted-icon {
  color: var(--accent-red);
}

.timecode-readout {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 12.5px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.timecode-current {
  color: var(--text-primary);
  font-weight: 500;
}

.timecode-current--active {
  color: var(--accent-blue);
}

.timecode-sep,
.timecode-total {
  color: var(--text-muted);
}

.slider-group {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.slider-label {
  font-size: 12px;
  color: var(--text-secondary);
}

.slider-input {
  width: 76px;
}

.value-pill {
  min-width: 46px;
  height: 24px;
  padding: 0 6px;
  border-radius: var(--radius);
  border: 1px solid var(--border-subtle);
  background: var(--bg-control);
  color: var(--text-secondary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 11px;
  cursor: pointer;
  transition: border-color 150ms ease, color 150ms ease, background-color 150ms ease;
}

.value-pill--modified {
  border-color: var(--accent-yellow-border);
  background: var(--accent-yellow-bg);
  color: var(--accent-yellow);
}

.value-pill:hover:not(:disabled) {
  border-color: var(--accent-blue-border);
  color: var(--text-primary);
}

.value-pill:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.transport-divider {
  width: 1px;
  height: 16px;
  background: var(--border-subtle);
  margin: 0 2px;
}
</style>
