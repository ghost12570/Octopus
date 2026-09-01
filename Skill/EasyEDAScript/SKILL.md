---
name: EasyEDAScript
description: 嘉立创EDA (EasyEDA) API开发与智能原理图连接工作流指南。支持基于JavaScript的原生API绘图/PCB布局与参数批处理，以及配合“原理图区域网络自动连接插件(jlc-schematic-region)”完成电路设计方案输出与JSON网络自动连接。
---

# EasyEDAScript 技能 🎨⚡

本技能涵盖嘉立创EDA (EasyEDA) 脚本开发体系与自动化电路设计连接工作流，支持两大核心业务场景：
1. **原生 JavaScript API 自动化**：通过 JS 脚本/插件直接创建图元、布线、修改 PCB 参数及绘制参数化图形。
2. **`jlc-schematic-region` 原理图连接工作流**：支持专业电路方案五步法设计输出，并根据原理图导出的真实位号 JSON 自动构建 `nets` 拓扑与连线。

---

## 一、双工作流核心指引 🧭

### 模式 A：原生 JavaScript API / 扩展插件
- **脚本入口**：编辑器菜单 ➔ **「高级」** ➔ **「扩展」** ➔ **「脚本 / 扩展配置」**。
- **单位基准**：SVG 像素存储（`1 pixel = 10 mil = 0.254 mm`）。
- **常用操作**：`api('getSource', ...)` / `api('applySource', ...)` 全量修改走线/过孔，或 `api('createShape', ...)` 放置图元。
- 📖 详细 API 手册见 [api_reference.md](api_reference.md) ，实战模板见 [examples.md](examples.md)。

---

### 模式 B：`jlc-schematic-region` 插件连接工作流 (两阶段闭环)
- **核心限制**：插件不负责放件/移件，仅负责网络自动连线。
- **阶段一（方案设计）**：AI 输出标准 5 大板块方案（方案说明、器件清单、连接表、设计检查、操作清单）。**严禁预设位号 (如R1) 或输出 JSON**，电容统一用 `uF`。
- **用户摆件**：用户放置器件并仅放置电源/地（+5V、GND等），通过插件导出当前连接 JSON。
- **阶段二（自动连接）**：AI 以最新导出的 JSON 为唯一基准，保留全部 components/pins，仅建立 `nets` 拓扑，输出完整可导入 JSON。
- 📖 完整 5 步规范与 JSON 11 条军规见 [jlc_schematic_region_workflow.md](jlc_schematic_region_workflow.md)。

---

## 二、子文档索引 📚
- 🔌 [jlc_schematic_region_workflow.md](jlc_schematic_region_workflow.md) -- 原理图设计 5 大板块输出标准与 `jlc-schematic-region` JSON 规范及 11 条修改军规
- 📘 [api_reference.md](api_reference.md) -- 嘉立创EDA 原生 API 完整手册、单位换算、图元属性及扩展插件架构
- 💡 [examples.md](examples.md) -- PCB批量改线宽/过孔、极坐标环形排布、数学曲线与原理图绘图实战脚本
