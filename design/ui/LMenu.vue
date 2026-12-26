<script setup lang="ts">
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from 'reka-ui'

export interface LMenuItem {
  key: string
  label: string
  hint?: string
  danger?: boolean
  separator?: boolean
}

defineProps<{ items: LMenuItem[] }>()
const emit = defineEmits<{ select: [string] }>()
</script>

<template>
  <DropdownMenuRoot>
    <!--
      as-child 是必须的：DropdownMenuTrigger 默认自己渲染一个 <button>，
      而调用方在 #trigger 里放的也是 <button>——不合并就会得到「按钮套按钮」，
      浏览器会提前闭合外层标签，DOM 结构与无障碍树都会乱。
    -->
    <DropdownMenuTrigger v-if="$slots.trigger" as-child>
      <slot name="trigger" />
    </DropdownMenuTrigger>
    <DropdownMenuTrigger v-else class="lmenu__trigger" aria-label="打开菜单">⋯</DropdownMenuTrigger>
    <DropdownMenuPortal>
      <DropdownMenuContent class="lmenu__content" :side-offset="4" align="end">
        <template v-for="item in items" :key="item.key">
          <DropdownMenuSeparator v-if="item.separator" class="lmenu__sep" />
          <DropdownMenuItem
            class="lmenu__item"
            :class="{ 'is-danger': item.danger }"
            @select="emit('select', item.key)"
          >
            <span class="lmenu__label">{{ item.label }}</span>
            <span v-if="item.hint" class="lmenu__hint">{{ item.hint }}</span>
          </DropdownMenuItem>
        </template>
      </DropdownMenuContent>
    </DropdownMenuPortal>
  </DropdownMenuRoot>
</template>

<style scoped>
.lmenu__trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: var(--h-ctl-sm);
  padding: 0 var(--sp-2);
  border: 1px solid transparent;
  border-radius: var(--r-1);
  color: var(--c-text-mute);
  font-size: var(--fs-sm);
}

.lmenu__trigger:hover,
.lmenu__trigger[data-state='open'] {
  border-color: var(--c-line-strong);
  color: var(--c-text);
}

.lmenu__trigger:active {
  background: var(--c-surface-3);
}
</style>

<!--
  弹层样式必须是**非 scoped** 的。

  reka 的 DropdownMenuContent 经过 Teleport 后，它渲染出来的那个节点是组件根节点，
  而 Vue 的作用域属性只会落到「根节点是普通元素」的组件上；这一层的根是
  Presence/Teleport，属性传不下去。实测该节点上没有任何 data-v-xxx，
  于是写在 <style scoped> 里的规则一条都不命中——弹层会变成无背景、无边框、
  position: static 的裸列表，直接压在页面内容上（这也是「更多」菜单看起来透底的根因）。

  改成全局块后靠 .lmenu__ 前缀隔离，不会影响其它组件。
-->
<style>

.lmenu__content {
  z-index: var(--z-popover);
  min-width: 176px;
  max-width: 340px;
  /* 14 个入口在 900px 高的屏上会顶到视口外，超过 60vh 就在面板内滚动 */
  max-height: min(60vh, 560px);
  overflow-y: auto;
  padding: 4px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-3);
}

/* 弹层入场 180ms：只动透明度与 scale，不碰 transform——浮动定位会写 transform */
.lmenu__content[data-state='open'] {
  animation: lmenu-in var(--dur-2) var(--ease-out);
}

@keyframes lmenu-in {
  from {
    opacity: 0;
    scale: 0.97;
  }
}

.lmenu__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-5);
  height: var(--h-ctl);
  padding: 0 10px;
  border-radius: calc(var(--r-1) - 2px);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
  cursor: pointer;
}

.lmenu__label {
  flex: 0 0 auto;
  white-space: nowrap;
}

.lmenu__item[data-highlighted] {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.lmenu__item.is-danger {
  color: var(--c-danger);
}

.lmenu__hint {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.lmenu__sep {
  height: 1px;
  margin: var(--sp-1) 0;
  background: var(--c-line);
}
</style>
