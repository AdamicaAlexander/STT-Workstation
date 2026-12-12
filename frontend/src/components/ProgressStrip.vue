<script setup lang="ts">
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { X } from 'lucide-vue-next'
import { useWorkstationStore } from '../stores/workstation'
import StatusDot from './ui/StatusDot.vue'

const store = useWorkstationStore()
const { globalErrorBanner, selectedSession } = storeToRefs(store)

const barState = computed<{
  tone: 'neutral' | 'blue' | 'green' | 'yellow' | 'red'
  pulse: boolean
  text: string
  pct: number
  metrics: string
}>(() => {
  if (globalErrorBanner.value) {
    return {
      tone: 'red',
      pulse: false,
      text: globalErrorBanner.value,
      pct: 100,
      metrics: 'Error',
    }
  }

  const sel = selectedSession.value
  if (!sel) {
    return {
      tone: 'neutral',
      pulse: false,
      text: 'Open an audio file from the sidebar to get started.',
      pct: 0,
      metrics: '',
    }
  }

  if (sel.kind === 'local') {
    const pct = Math.max(0, Math.min(100, Math.round(sel.uploadProgressPct)))
    return {
      tone: 'blue',
      pulse: true,
      text: sel.stageText || 'Opening audio file...',
      pct,
      metrics: `${pct}%`,
    }
  }

  const job = sel.job
  switch (job.status) {
    case 'LOCAL_ONLY':
      return {
        tone: 'neutral',
        pulse: false,
        text: job.current_stage || 'Opened locally. Click Upload to send to Google Drive.',
        pct: 0,
        metrics: 'Local',
      }
    case 'UPLOADING': {
      const pct = Math.max(1, Math.min(100, Math.round(job.progress_pct || 0)))
      return {
        tone: 'blue',
        pulse: true,
        text: job.current_stage || 'Uploading to Google Drive...',
        pct,
        metrics: `${pct}%`,
      }
    }
    case 'UPLOADED':
      return {
        tone: 'yellow',
        pulse: false,
        text: job.current_stage || 'Uploaded to Google Drive. Ready to transcribe.',
        pct: 100,
        metrics: 'Ready',
      }
    case 'PROCESSING_COLAB':
    case 'SYNCING_RESULTS': {
      const pct = Math.max(2, Math.min(100, Math.round(job.progress_pct || 0)))
      return {
        tone: 'blue',
        pulse: true,
        text: job.current_stage || 'Transcribing...',
        pct,
        metrics: `${pct}%`,
      }
    }
    case 'COMPLETED':
      return {
        tone: 'green',
        pulse: false,
        text: 'Transcription complete.',
        pct: 100,
        metrics: '100%',
      }
    case 'FAILED':
      return {
        tone: 'red',
        pulse: false,
        text: job.error_message || job.current_stage || 'Task failed.',
        pct: 100,
        metrics: 'Failed',
      }
    default:
      return {
        tone: 'neutral',
        pulse: false,
        text: 'Ready.',
        pct: 0,
        metrics: '',
      }
  }
})

const fillClass = computed(() => `progress-fill--${barState.value.tone}`)
const metricsClass = computed(() => `progress-metrics--${barState.value.tone}`)
</script>

<template>
  <div
    class="progress-bar-full"
    role="progressbar"
    :aria-valuenow="barState.pct"
    aria-valuemin="0"
    aria-valuemax="100"
    :aria-label="barState.text"
  >
    <!-- Translucent full-width fill + crisp 2px bottom accent line -->
    <div
      v-if="barState.pct > 0"
      class="progress-fill-layer"
      :class="fillClass"
      :style="{ width: `${barState.pct}%` }"
      aria-hidden="true"
    />

    <!-- Embedded text sitting cleanly on top with high contrast -->
    <div class="progress-content">
      <div class="progress-left">
        <StatusDot :tone="barState.tone" :pulse="barState.pulse" size="sm" />
        <span class="progress-text" :title="barState.text">{{ barState.text }}</span>
      </div>

      <div class="progress-right">
        <span v-if="barState.metrics" class="progress-metrics tabular-nums" :class="metricsClass">
          {{ barState.metrics }}
        </span>

        <button
          v-if="globalErrorBanner"
          type="button"
          class="dismiss-error-btn"
          aria-label="Dismiss error"
          @click="globalErrorBanner = null"
        >
          <X :size="13" :stroke-width="1.75" />
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.progress-bar-full {
  position: relative;
  width: 100%;
  height: 32px;
  background: var(--bg-rail);
  border-bottom: 1px solid var(--border-subtle);
  overflow: hidden;
  flex-shrink: 0;
  user-select: none;
}

.progress-fill-layer {
  position: absolute;
  inset: 0 auto 0 0;
  pointer-events: none;
  transition: width 220ms ease, background-color 200ms ease;
}

.progress-fill-layer::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2px;
}

.progress-fill--blue {
  background: var(--progress-blue-fill);
}

.progress-fill--blue::after {
  background: var(--accent-blue);
}

.progress-fill--green {
  background: var(--progress-green-fill);
}

.progress-fill--green::after {
  background: var(--accent-green);
}

.progress-fill--yellow {
  background: var(--progress-yellow-fill);
}

.progress-fill--yellow::after {
  background: var(--accent-yellow);
}

.progress-fill--red {
  background: var(--progress-red-fill);
}

.progress-fill--red::after {
  background: var(--accent-red);
}

.progress-fill--neutral {
  background: transparent;
}

.progress-content {
  position: relative;
  z-index: 1;
  height: 100%;
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.progress-left {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.progress-text {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.progress-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.progress-metrics {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--text-secondary);
}

.progress-metrics--blue {
  color: var(--accent-blue);
}

.progress-metrics--green {
  color: var(--accent-green);
}

.progress-metrics--yellow {
  color: var(--accent-yellow);
}

.progress-metrics--red {
  color: var(--accent-red);
}

.dismiss-error-btn {
  width: 22px;
  height: 22px;
  border-radius: var(--radius);
  border: none;
  background: transparent;
  color: var(--text-secondary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.dismiss-error-btn:hover {
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.08);
}
</style>
