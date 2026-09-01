# EasyEDA 脚本实战示例与模板 💡

本文件提供了嘉立创EDA开发中常见场景的开箱即用 JavaScript 脚本。

---

## 示例 1：PCB 批量修改走线线宽与过孔尺寸

**应用场景**：打样或改版时，需要将全板走线最小线宽由 6mil 加粗至 10mil，并统一调整过孔孔径。

```javascript
/**
 * 批量修改 PCB 所有走线与过孔参数
 */
(function modifyTracksAndVias() {
    // 1. 获取当前 PCB 的 JSON 数据
    var pcbJson = api('getSource', { type: "json" });
    if (!pcbJson) {
        alert("请先打开一个 PCB 文档！");
        return;
    }

    var targetTrackWidth = api('valConvert', { type: 'real2canvas', val: '10mil' }); // 10mil = 1 pixel
    var targetViaHole = api('valConvert', { type: 'real2canvas', val: '12mil' });    // 孔径 12mil
    var targetViaDiameter = api('valConvert', { type: 'real2canvas', val: '24mil' });// 外径 24mil

    // 2. 遍历并修改走线
    if (pcbJson.TRACK) {
        for (var trackId in pcbJson.TRACK) {
            if (pcbJson.TRACK.hasOwnProperty(trackId)) {
                pcbJson.TRACK[trackId].strokeWidth = targetTrackWidth;
            }
        }
    }

    // 3. 遍历并修改过孔
    if (pcbJson.VIA) {
        for (var viaId in pcbJson.VIA) {
            if (pcbJson.VIA.hasOwnProperty(viaId)) {
                pcbJson.VIA[viaId].holeR = targetViaHole / 2; // 半径
                pcbJson.VIA[viaId].diameter = targetViaDiameter;
            }
        }
    }

    // 4. 将修改写回当前活动画布
    api('applySource', { source: pcbJson, createNew: false });
    console.log("PCB 走线与过孔批量修改完成！");
})();
```

---

## 示例 2：参数化绘制花瓣 / 莲花图形 (SVG Path)

**应用场景**：在原理图或 PCB 丝印层自动生成数学曲线、艺术图案或定制板框。

```javascript
/**
 * 绘制莲花图形到画布
 */
(function drawLotusArt() {
    api('insertShape', [
        {
            shapeTypeName: "path",
            fillColor: "none",
            pathString: generateLotusPath(500, 500, 6, 80, 40),
            strokeColor: "#ff00ff",
            strokeStyle: 0,
            strokeWidth: "2"
        }
    ]);

    function generateLotusPath(cx, cy, petals, outerR, innerR) {
        var pathD = '';
        function p(x, y) {
            return (x + cx) + ' ' + (y + cy);
        }

        for (var i = 0; i < petals; i++) {
            var angle = i * Math.PI / petals;
            var angle2 = (i / petals + 0.5) * Math.PI;
            var x = outerR * Math.cos(angle);
            var y = outerR * Math.sin(angle);
            var x2 = innerR * Math.cos(angle2);
            var y2 = innerR * Math.sin(angle2);

            pathD += 'M' + p(x, y)
                   + 'C' + p(x2, y2) + ' ' + p(-x2, -y2) + ' ' + p(-x, -y)
                   + 'C' + p(x2, y2) + ' ' + p(-x2, -y2) + ' ' + p(x, y);
        }
        return pathD;
    }
})();
```

---

## 示例 3：圆形阵列自动放置元件 (如时钟 LED 灯盘)

**应用场景**：制作旋转 LED、表盘时钟或环形传感器阵列，手动对齐角度非常耗时，使用代码一键排布。

```javascript
/**
 * 环形阵列排布 12 颗 0603 LED
 */
(function createCircleLedArray() {
    var centerX = 400; // 中心 X 坐标 (像素)
    var centerY = 400; // 中心 Y 坐标 (像素)
    var radius = api('valConvert', { type: 'real2canvas', val: '25mm' }); // 半径 25mm
    var count = 12;    // 12 个 LED

    for (var i = 0; i < count; i++) {
        var angle = (i * 2 * Math.PI) / count;
        var posX = centerX + radius * Math.cos(angle);
        var posY = centerY + radius * Math.sin(angle);
        var rotationDeg = (i * 360 / count) + 90; // 自动法向朝向

        // 放置 0603 封装
        api('createShape', {
            shapeType: 'pcblib',
            from: 'GeneralPackages',
            title: 'LED0603',
            x: Math.round(posX),
            y: Math.round(posY)
        });
    }
    console.log("环形 LED 阵列放置完成！");
})();
```

---

## 示例 4：自动放置原理图器件与网络标签

**应用场景**：自动化构建原理图基础接口模块。

```javascript
(function buildSchematicDemo() {
    // 1. 放置排针
    api('createShape', {
        shapeType: 'schlib',
        from: 'EasyEDALibs',
        title: 'HDR2X2',
        x: 350,
        y: 300
    });

    // 2. 放置 VCC 与 GND
    api('createShape', {
        shapeType: 'netLabel_VCC',
        x: 350,
        y: 260
    });

    api('createShape', {
        shapeType: 'netLabel_GND',
        x: 350,
        y: 360
    });
})();
```
