/** 可搜索下拉的选项类型：页面构造选项时复用，避免各处重复声明。 */
export interface ComboOption {
  value: string
  label: string
  note?: string
}
