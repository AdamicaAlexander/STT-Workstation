<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { useWorkstationStore } from './stores/workstation'
import AccountModal from './components/AccountModal.vue'
import ConfirmModal from './components/ConfirmModal.vue'
import ProgressStrip from './components/ProgressStrip.vue'
import SessionsSidebar from './components/SessionsSidebar.vue'
import TopControlBar from './components/TopControlBar.vue'
import TranscriptPane from './components/TranscriptPane.vue'
import WaveformDeck from './components/WaveformDeck.vue'

const store = useWorkstationStore()

onMounted(() => {
  void store.init()
})

onBeforeUnmount(() => {
  store.dispose()
})
</script>

<template>
  <div class="workstation-root">
    <SessionsSidebar />

    <div class="main-stage">
      <TopControlBar />
      <ProgressStrip />
      <WaveformDeck />
      <TranscriptPane />
    </div>

    <AccountModal />
    <ConfirmModal />
  </div>
</template>

<style scoped>
.workstation-root {
  height: 100vh;
  width: 100vw;
  display: flex;
  overflow: hidden;
  background: var(--bg-canvas);
  color: var(--text-primary);
}

.main-stage {
  flex: 1;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
