<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    variant?: 'default' | 'primary' | 'blue-soft' | 'green-soft' | 'attention' | 'danger' | 'ghost'
    size?: 'sm' | 'md' | 'lg'
    iconOnly?: boolean
    hoverDanger?: boolean
    disabled?: boolean
    type?: 'button' | 'submit' | 'reset'
    title?: string
    ariaLabel?: string
  }>(),
  {
    variant: 'default',
    size: 'md',
    iconOnly: false,
    hoverDanger: false,
    disabled: false,
    type: 'button',
    title: undefined,
    ariaLabel: undefined,
  },
)

const buttonClasses = computed(() => [
  'base-btn',
  `base-btn--${props.variant}`,
  `base-btn--${props.size}`,
  {
    'base-btn--icon-only': props.iconOnly,
    'base-btn--hover-danger': props.hoverDanger,
  },
])
</script>

<template>
  <button
    :type="props.type"
    :disabled="props.disabled"
    :title="props.title"
    :aria-label="props.ariaLabel || props.title"
    :class="buttonClasses"
  >
    <slot />
  </button>
</template>

<style scoped>
.base-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: var(--radius);
  border: 1px solid var(--border-control);
  background: var(--bg-control);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
  transition:
    background-color 150ms ease,
    border-color 150ms ease,
    color 150ms ease,
    opacity 150ms ease;
}

.base-btn--sm {
  height: var(--ctrl-height-sm);
  padding: 0 9px;
  font-size: 12px;
}

.base-btn--md {
  height: var(--ctrl-height);
  padding: 0 11px;
}

.base-btn--lg {
  height: 36px;
  padding: 0 14px;
  font-size: 13px;
}

.base-btn--icon-only.base-btn--sm {
  width: var(--ctrl-height-sm);
  padding: 0;
}

.base-btn--icon-only.base-btn--md {
  width: var(--ctrl-height);
  padding: 0;
}

.base-btn--default:hover:not(:disabled) {
  background: var(--bg-control-hover);
  border-color: var(--accent-blue-border);
}

.base-btn--ghost {
  background: transparent;
  border-color: transparent;
  color: var(--text-secondary);
}

.base-btn--ghost:hover:not(:disabled) {
  background: var(--bg-control-hover);
  color: var(--text-primary);
}

.base-btn--primary {
  background: var(--accent-blue-solid);
  border-color: var(--accent-blue);
  color: #ffffff;
}

.base-btn--primary:hover:not(:disabled) {
  background: var(--accent-blue-solid-hover);
  border-color: hsl(220 50% 70%);
}

.base-btn--blue-soft {
  background: var(--accent-blue-bg);
  border-color: var(--accent-blue-border);
  color: var(--accent-blue);
}

.base-btn--blue-soft:hover:not(:disabled) {
  background: var(--accent-blue-bg-hover);
  border-color: var(--accent-blue);
  color: var(--text-primary);
}

.base-btn--green-soft {
  background: var(--accent-green-bg);
  border-color: var(--accent-green-border);
  color: var(--accent-green);
}

.base-btn--green-soft:hover:not(:disabled) {
  background: var(--accent-green-bg-hover);
  border-color: var(--accent-green);
  color: var(--text-primary);
}

.base-btn--attention {
  background: var(--accent-yellow-bg);
  border-color: var(--accent-yellow-border);
  color: var(--accent-yellow);
}

.base-btn--attention:hover:not(:disabled) {
  background: var(--accent-yellow-bg-hover);
  border-color: var(--accent-yellow);
  color: var(--text-primary);
}

.base-btn--danger {
  background: var(--accent-red-bg);
  border-color: var(--accent-red-border);
  color: var(--accent-red);
}

.base-btn--danger:hover:not(:disabled) {
  background: var(--accent-red-bg-hover);
  border-color: var(--accent-red);
  color: var(--text-primary);
}

.base-btn--hover-danger:hover:not(:disabled) {
  background: var(--accent-red-bg-hover);
  border-color: var(--accent-red);
  color: var(--accent-red);
}

.base-btn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}
</style>
