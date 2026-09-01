import sys
import os
import json

def ensure_gguf_installed():
    """
    检查并确保 gguf 库已安装。若未安装，则自动调用 pip 进行安装。
    """
    try:
        import gguf
    except ImportError:
        print("gguf package not found, attempting to install it...", file=sys.stderr)
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "gguf"])

def decode_field_value(field):
    """
    精确解析 ReaderField 中的真实值，避免原始 ASCII 字节列表格式的直接输出。
    """
    import gguf
    if not hasattr(field, "types") or len(field.types) == 0:
        return str(field)
    
    gtype = field.types[0]
    
    # 字符串类型解析
    if gtype == gguf.GGUFValueType.STRING:
        return bytes(field.parts[-1]).decode('utf-8', errors='replace')
    
    # 数组类型解析
    elif gtype == gguf.GGUFValueType.ARRAY:
        element_type = field.types[1]
        array_values = []
        for idx in field.data:
            part = field.parts[idx]
            if element_type == gguf.GGUFValueType.STRING:
                array_values.append(bytes(part).decode('utf-8', errors='replace'))
            else:
                if len(part) == 1:
                    val = part[0]
                    array_values.append(val.item() if hasattr(val, "item") else val)
                else:
                    array_values.append(part.tolist())
        return array_values
    
    # 其他标量数值类型解析
    else:
        val = field.parts[-1]
        if len(val) == 1:
            scalar = val[0]
            return scalar.item() if hasattr(scalar, "item") else scalar
        return val.tolist()

def parse_gguf_header(filepath):
    """
    解析 GGUF 文件头信息并输出为规范的 JSON 格式。
    """
    ensure_gguf_installed()
    import gguf
    
    if not os.path.exists(filepath):
        print(json.dumps({"error": f"File not found at {filepath}"}))
        sys.exit(1)
        
    try:
        reader = gguf.GGUFReader(filepath)
        
        metadata = {}
        for key, field in reader.fields.items():
            # 忽略繁重或敏感的词汇库数据
            if "tokenizer" in key or "split" in key:
                continue
            try:
                val = decode_field_value(field)
                
                # 截断过长的数组，以保持输出可读
                if isinstance(val, list) and len(val) > 50:
                    val = val[:10] + [f"... (truncated, total size: {len(val)})"]
                
                metadata[key] = val
            except Exception as e:
                metadata[key] = f"<Error parsing field: {str(e)}>"
            
        tensor_info = {
            "tensor_count": len(reader.tensors),
        }
        
        # 统计所有张量的类型和数量
        type_counts = {}
        for tensor in reader.tensors:
            try:
                t_type = tensor.tensor_type.name if hasattr(tensor.tensor_type, 'name') else str(tensor.tensor_type)
            except:
                t_type = "Unknown"
            type_counts[t_type] = type_counts.get(t_type, 0) + 1
            
        tensor_info["tensor_types"] = type_counts
        
        result = {
            "metadata": metadata,
            "tensor_summary": tensor_info
        }
        
        # 将结果以格式化 JSON 打印输出
        print(json.dumps(result, indent=2, ensure_ascii=False))
        
    except Exception as e:
        print(json.dumps({"error": f"Error parsing GGUF file: {str(e)}"}))
        sys.exit(1)

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python gguf_parser.py <path_to_gguf_file>", file=sys.stderr)
        sys.exit(1)
        
    parse_gguf_header(sys.argv[1])