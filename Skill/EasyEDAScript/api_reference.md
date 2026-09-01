# 嘉立创EDA (EasyEDA) API & 数据结构深度参考手册 📚

本手册基于 EasyEDA 官方源码规范与 `easyeda-documents` 仓库深度提炼，涵盖底层数据结构、JSON 树模型、API 函数集及完整扩展插件开发架构。

---

## 1. 坐标与单位系统

### 1.1 单位换算基准
EasyEDA 所有图元内部坐标与尺寸均以 **像素 (pixel)** 为存储基准：
- **`1 pixel = 10 mil`**
- **`1 pixel = 0.254 mm`**
- **`1 pixel = 0.01 inch`**

### 1.2 单位转换 API
- `api('unitConvert', { type: 'mm2pixel', value: 10 })`：毫米转像素。
- `api('unitConvert', { type: 'mil2pixel', value: 10 })`：mil转像素。
- `api('valConvert', { type: 'real2canvas', val: '20mil' })`：带单位字符串快速转像素值。
- `api('valConvert', { type: 'canvas2real', val: 400 })`：画布像素值转真实单位数值。
- `api('coordConvert', { type: 'real2canvas', x: 400, y: '300mm' })`：实际坐标转画布像素坐标。

---

## 2. 文档数据结构与 JSON 树模型 (File Object Model)

EasyEDA 支持通过 `api('getSource', {type: 'json'})` 获取文档的完整 JSON 树。

### 2.1 核心字段与规则
- **`itemOrder` (绘制顺序数组)**：JSON 对象本身无序，EasyEDA 使用 `itemOrder: ["gge1", "gge2", ...]` 维护图元的渲染先后与层级顺序。
- **`SIGNALS` (PCB 网络分组)**：EasyEDA 会将相同网络名（net）的图元归集在 SIGNALS 数组中。

### 2.2 原理图 JSON 图元结构 (Schematic ShapeTypes)
所有图元存放在对应类型的根 key 下，以图元唯一 ID（如 `gge48`）作为键名：
- **`wire` (导线)**：
  ```json
  "wire": {
    "gge48": {
      "gId": "gge48",
      "strokeColor": "#008800",
      "strokeWidth": "1",
      "strokeStyle": 0,
      "fillColor": "none",
      "pointArr": [{ "x": 290, "y": 430 }, { "x": 370, "y": 430 }, { "x": 370, "y": 490 }]
    }
  }
  ```
- **`schlib` (原理图符号/器件)**：内含子图元（如 `pin`、`polyline`、`path`、`annotation`、`head`）。
- **`netlabel` / `netflag`**：网络名称标签与电源/地符号（`netLabel_GND`、`netLabel_VCC`、`netLabel_+5V` 等）。
- **`junction`**：导线相交连接圆点。
- **`no_connect_flag`**：悬空未连接标志。

### 2.3 PCB JSON 图元结构 (PCB ShapeTypes)
- **`TRACK` (走线)**：
  ```json
  "TRACK": {
    "gge6": {
      "gId": "gge6",
      "layerid": "1",
      "net": "GND",
      "strokeWidth": 1,
      "pointArr": [{ "x": 357, "y": 171 }, { "x": 456, "y": 171 }]
    }
  }
  ```
- **`PAD` (焊盘)**：包含 `layerid`, `shape` (ELLIPSE/RECT), `width`, `height`, `holeR` (内孔半径), `net`, `number`。
- **`VIA` (过孔)**：包含 `x`, `y`, `holeR`, `diameter`, `net`。
- **`FOOTPRINT` (PCB封装)**：包含子图元 `PAD`, `TRACK`, `ARC`, `TEXT` 等。
- **`COPPERAREA` (铺铜)** / **`SOLIDREGION` (实心填充/挖空/NPTH)**。
- **`HOLE` (机械安装孔)** / **`DIMENSION` (尺寸标注)**。

---

## 3. 核心 API 方法详解

### 3.1 读写与源数据
- `api('getSource', { type: 'json' })`：获取文档 JSON 对象。
- `api('getSource', { type: 'compress' })`：获取轻量级压缩文本（使用 `~` 属性分隔、`` ` `` 键值分隔、`#@$` 拼接图元）。
- `api('getSource', { type: 'svg' })`：导出 SVG 格式矢量图。
- `api('applySource', { source: json, createNew: false })`：应用源数据到当前活动窗口（设为 `true` 则打开新标签页）。

### 3.2 创建图元 `api('createShape', ...)`
- **放置库器件**：
  ```javascript
  api('createShape', { shapeType: 'schlib', from: 'EasyEDALibs', title: '556_DIL14', x: 400, y: 300 });
  api('createShape', { shapeType: 'pcblib', from: 'GeneralPackages', title: 'C0402', x: 400, y: 300 });
  ```
- **放置网络标签**：
  ```javascript
  api('createShape', { shapeType: 'netLabel_GND', x: 300, y: 300 });
  ```
- **精确属性创建**：
  ```javascript
  api('createShape', {
      shapeType: "PAD",
      jsonCache: {
          gId: "gge5",
          layerid: "11",
          shape: "ELLIPSE",
          x: 382,
          y: 208,
          net: "GND",
          width: 6,
          height: 6,
          number: "1",
          holeR: 1.8
      }
  });
  ```

### 3.3 修改图元 `api('updateShape', ...)`
按 `shapeType` 和 `gId` 精确更新指定属性：
```javascript
api('updateShape', {
    shapeType: "TRACK",
    jsonCache: {
        gId: "gge5",
        strokeWidth: 2
    }
});
```

### 3.4 空间几何操控指令
| 操作 | API 语法 |
| :--- | :--- |
| **选择** | `api('select', { ids: ["gge2", "gge3"] })` / `api('selectNone')` |
| **查询选中** | `var ids = api('getSelectedIds');` |
| **克隆/删除** | `api('clone', { ids: [...] })` / `api('delete', { ids: [...] })` |
| **相对移动** | `api('moveObjs', { objs: ["gge2"], addX: 20, addY: 0 })` |
| **绝对移动** | `api('moveObjsTo', { objs: ["gge2"], x: 400, y: 300 })` |
| **旋转** | `api('rotate', { ids: ["gge2"], degree: 90 })` / `rotate_left` / `rotate_right` |
| **翻转** | `api('fliph', { ids: ["gge2"] })` / `api('flipv', { ids: ["gge2"] })` |
| **对齐** | `api('align_left', { ids: ["gge2", "gge3"] })` / `align_top` / `align_bottom` |

---

## 4. 扩展插件开发架构 (Full Extension Framework)

完整的 EasyEDA 扩展插件目录结构：
```
MyExtension/
├── manifest.json   # 插件配置清单
├── main.js         # 主逻辑脚本
└── icon.svg        # 工具栏图标
```

### 4.1 `manifest.json` 模板
```json
{
    "name": "My Extension",
    "description": "EasyEDA 自动化扩展插件",
    "version": "1.0",
    "icons": {
        "default": "icon.svg"
    },
    "scripts": [ "main.js" ]
}
```

### 4.2 `main.js` 核心机制
- **`createToolbarButton`**：注册顶部快捷按钮及下拉菜单。
- **`createExtensionMenu`**：注册到主菜单「高级」➔「扩展」。
- **`createCommand`**：命令路由表，用于接收 UI 点击并派发任务。
- **`createDialog`**：创建 EasyUI 对话框与表单配置面板。
- **`editorCall`**：调用底层编辑器内置命令（如 `setColors`, `getConfig`）。
