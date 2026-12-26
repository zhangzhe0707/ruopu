/** 树形数据的公共类型：LTree 与 LTreeSelect 共用，放在 lib 避免组件互相 import 类型。 */
export interface TreeNode {
  id: string
  label: string
  children?: TreeNode[]
  disabled?: boolean
  badge?: string
}

export function flattenTree(list: TreeNode[]): TreeNode[] {
  return list.reduce<TreeNode[]>(
    (acc, node) => acc.concat(node, node.children ? flattenTree(node.children) : []),
    [],
  )
}

export function countTree(list: TreeNode[]): number {
  return list.reduce((sum, node) => sum + 1 + (node.children ? countTree(node.children) : 0), 0)
}
