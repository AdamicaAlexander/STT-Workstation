<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, shallowRef, useTemplateRef } from 'vue'
import { Check, ChevronDown } from 'lucide-vue-next'
import type { SelectOption } from '../../utils/constants'

const props = withDefaults(
  defineProps<{
    options: readonly SelectOption[]
    disabled?: boolean
    ariaLabel?: string
    title?: string
    widthClass?: string
  }>(),
  {
    disabled: false,
    ariaLabel: undefined,
    title: undefined,
    widthClass: '',
  },
)

const model = defineModel<string>({ required: true })

const emit = defineEmits<{
  change: [value: string]
}>()

const triggerRef = useTemplateRef<HTMLButtonElement>('trigger')
const menuRef = useTemplateRef<HTMLDivElement>('menu')
const isOpen = shallowRef(false)
const highlightedIndex = shallowRef(0)
const menuPos = shallowRef<{ left: string; top?: string; bottom?: string; minWidth: string }>({
  left: '0px',
  top: '0px',
  minWidth: '140px',
})

const selectedIndex = computed(() =>
  Math.max(
    0,
    props.options.findIndex((o) => o.value === model.value),
  ),
)

const selectedLabel = computed(
  () => props.options[selectedIndex.value]?.label ?? model.value ?? '',
)

function updatePosition() {
  const btn = triggerRef.value
  if (!btn) return
  const rect = btn.getBoundingClientRect()
  const spaceBelow = window.innerHeight - rect.bottom
  const menuEstHeight = Math.min(280, props.options.length * 32 + 12)
  const openUpward = spaceBelow < menuEstHeight + 12 && rect.top > spaceBelow

  menuPos.value = openUpward
    ? {
        left: `${Math.min(rect.left, window.innerWidth - Math.max(rect.width, 180) - 8)}px`,
        bottom: `${window.innerHeight - rect.top + 6}px`,
        minWidth: `${Math.max(rect.width, 168)}px`,
      }
    : {
        left: `${Math.min(rect.left, window.innerWidth - Math.max(rect.width, 180) - 8)}px`,
        top: `${rect.bottom + 6}px`,
        minWidth: `${Math.max(rect.width, 168)}px`,
      }
}

async function openMenu() {
  if (props.disabled) return
  highlightedIndex.value = selectedIndex.value
  updatePosition()
  isOpen.value = true
  window.addEventListener('pointerdown', onOutsidePointerDown)
  window.addEventListener('resize', closeMenu)
  await nextTick()
  const activeItem = menuRef.value?.querySelector<HTMLElement>('[data-selected="true"]')
  activeItem?.scrollIntoView({ block: 'nearest' })
}

function closeMenu() {
  if (!isOpen.value) return
  isOpen.value = false
  window.removeEventListener('pointerdown', onOutsidePointerDown)
  window.removeEventListener('resize', closeMenu)
}

function toggleMenu() {
  if (isOpen.value) {
    closeMenu()
  } else {
    void openMenu()
  }
}

function selectOption(opt: SelectOption) {
  if (opt.value !== model.value) {
    model.value = opt.value
    emit('change', opt.value)
  }
  closeMenu()
  triggerRef.value?.focus()
}

function onOutsidePointerDown(event: PointerEvent) {
  const target = event.target as HTMLElement | null
  if (!target) return
  if (triggerRef.value?.contains(target)) return
  if (menuRef.value?.contains(target)) return
  closeMenu()
}

function onTriggerKeyDown(event: KeyboardEvent) {
  if (props.disabled) return
  if (event.key === 'Escape') {
    if (isOpen.value) {
      event.preventDefault()
      closeMenu()
    }
    return
  }
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    if (!isOpen.value) {
      void openMenu()
    } else {
      const opt = props.options[highlightedIndex.value]
      if (opt) selectOption(opt)
    }
    return
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (!isOpen.value) {
      void openMenu()
    } else {
      highlightedIndex.value = Math.min(props.options.length - 1, highlightedIndex.value + 1)
    }
    return
  }
  if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (!isOpen.value) {
      void openMenu()
    } else {
      highlightedIndex.value = Math.max(0, highlightedIndex.value - 1)
    }
  }
}

onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onOutsidePointerDown)
  window.removeEventListener('resize', closeMenu)
})
</script>

<template>
  <div class="select-wrap" :class="props.widthClass">
    <button
      ref="trigger"
      type="button"
      class="select-trigger"
      :class="{ 'select-trigger--open': isOpen }"
      :disabled="props.disabled"
      :aria-label="props.ariaLabel"
      :aria-expanded="isOpen"
      aria-haspopup="listbox"
      :title="props.title || selectedLabel"
      @click="toggleMenu"
      @keydown="onTriggerKeyDown"
    >
      <span class="select-value">{{ selectedLabel }}</span>
      <ChevronDown
        class="select-chevron"
        :class="{ 'select-chevron--open': isOpen }"
        :size="14"
        :stroke-width="1.75"
        aria-hidden="true"
      />
    </button>

    <Teleport to="body">
      <div
        v-if="isOpen"
        ref="menu"
        class="select-menu"
        :style="menuPos"
        role="listbox"
        :aria-label="props.ariaLabel"
      >
        <button
          v-for="(opt, idx) in props.options"
          :key="opt.value"
          type="button"
          class="select-option"
          :class="{
            'select-option--selected': opt.value === model,
            'select-option--highlighted': idx === highlightedIndex,
          }"
          role="option"
          :aria-selected="opt.value === model"
          :data-selected="opt.value === model ? 'true' : undefined"
          @mouseenter="highlightedIndex = idx"
          @click="selectOption(opt)"
        >
          <span class="select-option-label">{{ opt.label }}</span>
          <Check
            v-if="opt.value === model"
            class="select-option-check"
            :size="13"
            :stroke-width="2"
            aria-hidden="true"
          />
        </button>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.select-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.select-trigger {
  width: 100%;
  height: var(--ctrl-height);
  padding: 0 8px 0 10px;
  border-radius: var(--radius);
  border: 1px solid var(--border-control);
  background-color: var(--bg-control);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  cursor: pointer;
  user-select: none;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.select-trigger:hover:not(:disabled) {
  background-color: var(--bg-control-hover);
  border-color: var(--accent-blue-border);
}

.select-trigger--open {
  border-color: var(--accent-blue);
  background-color: var(--bg-control-hover);
}

.select-trigger:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.select-value {
  flex: 1;
  min-width: 0;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.select-chevron {
  flex-shrink: 0;
  color: var(--text-secondary);
  transition: transform 150ms ease;
}

.select-chevron--open {
  transform: rotate(180deg);
}
</style>

<style>
.select-menu {
  position: fixed;
  z-index: 450;
  max-height: 280px;
  overflow-y: auto;
  padding: 4px;
  border-radius: var(--radius);
  border: 1px solid var(--border-control);
  background: var(--bg-surface);
  box-shadow: 0 16px 44px rgba(0, 0, 0, 0.86);
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.select-option {
  width: 100%;
  min-height: 30px;
  padding: 0 8px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 12.5px;
  font-weight: 400;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  text-align: left;
  cursor: pointer;
  transition: background-color 120ms ease, color 120ms ease;
}

.select-option--highlighted,
.select-option:hover {
  background: var(--bg-control-hover);
  color: var(--text-primary);
}

.select-option--selected {
  color: var(--text-primary);
  font-weight: 500;
}

.select-option-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.select-option-check {
  flex-shrink: 0;
  color: var(--accent-blue);
}
</style>
