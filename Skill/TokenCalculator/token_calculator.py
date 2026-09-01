import os
import argparse

try:
    import tiktoken
except ImportError:
    tiktoken = None
    print("WARNING: tiktoken library is not installed. Will use character count / 4 as a fallback estimation.")

def count_tokens(text: str, encoding_name: str = "cl100k_base") -> int:
    """
    计算给定字符串的 Token 数量。
    默认使用 cl100k_base 编码（适用于 GPT-3.5/GPT-4 系列模型）。
    """
    if tiktoken:
        try:
            encoding = tiktoken.get_encoding(encoding_name)
            return len(encoding.encode(text))
        except Exception as e:
            print(f"Error using tiktoken: {e}. Falling back to approximation.")
    
    # Fallback approximation: 1 token ≈ 4 chars for English, might be 1:1 or 2:1 for Chinese.
    # Using a simple 1 token = 2 chars average for mixed content if tiktoken is not available.
    return len(text) // 2

def main():
    parser = argparse.ArgumentParser(description="Calculate the approximate number of tokens in a text file.")
    parser.add_argument("file_path", type=str, help="Path to the text file")
    parser.add_argument("--encoding", type=str, default="cl100k_base", help="Encoding name (default: cl100k_base)")
    
    args = parser.parse_args()
    
    if not os.path.isfile(args.file_path):
        print(f"Error: File '{args.file_path}' does not exist.")
        return

    try:
        with open(args.file_path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as e:
        print(f"Error reading file '{args.file_path}': {e}")
        return

    tokens = count_tokens(text, args.encoding)
    print(f"File: {args.file_path}")
    print(f"Characters: {len(text)}")
    print(f"Estimated Tokens ({args.encoding}): {tokens}")

if __name__ == "__main__":
    main()