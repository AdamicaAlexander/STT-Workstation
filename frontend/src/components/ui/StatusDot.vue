<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    tone?: 'neutral' | 'blue' | 'green' | 'yellow' | 'red'
    pulse?: boolean
    size?: 'sm' | 'md'
  }>(),
  {
    tone: 'neutral',
    pulse: false,
    size: 'md',
  },
)

const dotClasses = computed(() => [
  'status-dot',
  `status-dot--${props.tone}`,
  `status-dot--${props.size}`,
  { 'status-dot--pulse': props.pulse },
])
</script>

<template>
  <span :class="dotClasses" aria-hidden="true" />
</template>

<style scoped>
.status-dot {
  display: inline-block;
  border-radius: 9999px;
  flex-shrink: 0;
}

.status-dot--sm {
  width: 6px;
  height: 6px;
}

.status-dot--md {
  width: 7px;
  height: 7px;
}

.status-dot--neutral {
  background: var(--text-muted);
}

.status-dot--blue {
  background: var(--accent-blue);
}

.status-dot--green {
  background: var(--accent-green);
}

.status-dot--yellow {
  background: var(--accent-yellow);
}

.status-dot--red {
  background: var(--accent-red);
}

.status-dot--pulse {
  animation: dotPulse 1.6s ease-in-out infinite;
}

@keyframes dotPulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.35;
  }
}
</style>
