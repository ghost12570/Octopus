"""
MarkItDown Document Conversion Skill Helper Script
This script provides utility functions to convert various document formats (PDF, DOCX, XLSX, PPTX, HTML, Images, etc.) 
to Markdown format using Microsoft's MarkItDown library.
Now supports page range limits for PDF files.
"""

import os
import sys
import tempfile
from pathlib import Path
from markitdown import MarkItDown

def ConvertFileToMarkdown(inputFilePath: str, outputFilePath: str = None, startPage: int = None, endPage: int = None) -> str:
    """
    Converts a given document file to Markdown format.
    
    Parameters:
        inputFilePath (str): The absolute or relative path to the input file.
        outputFilePath (str): Optional. The path where the converted markdown file should be saved.
                              If not provided, a .md file with the same base name will be created in the same directory.
        startPage (int): Optional. The starting page number (1-based, inclusive) for PDF files.
        endPage (int): Optional. The ending page number (1-based, inclusive) for PDF files.
                              
    Returns:
        str: The absolute path of the generated markdown file, or None if conversion failed.
    """
    # Verify if input file exists
    inputPath = Path(inputFilePath).resolve()
    if not inputPath.exists():
        print(f"Error: Input file does not exist at {inputPath}")
        return None
        
    # Auto-generate output path if not provided
    if outputFilePath is None:
        outputPath = inputPath.with_suffix(".md")
    else:
        outputPath = Path(outputFilePath).resolve()
        
    tempPdfPath = None
    actualInputPath = inputPath

    try:
        # Check if page range is requested and if the file is a PDF
        isPdf = inputPath.suffix.lower() == ".pdf"
        hasPageRange = (startPage is not None) or (endPage is not None)

        if hasPageRange:
            if not isPdf:
                print("Warning: Page range limitations are only supported for PDF files. The entire file will be converted.")
            else:
                # Perform PDF cropping first
                print(f"Extracting pages (Start: {startPage}, End: {endPage}) from {inputPath} ...")
                try:
                    from pypdf import PdfReader, PdfWriter
                except ImportError:
                    print("Error: 'pypdf' library is required for PDF page slicing but not installed.")
                    return None

                reader = PdfReader(str(inputPath))
                totalPages = len(reader.pages)
                
                # Normalize page indices (1-based to 0-based)
                startIdx = (startPage - 1) if startPage is not None else 0
                endIdx = endPage if endPage is not None else totalPages
                
                # Bounds check & handling negative indexing if needed
                if startIdx < 0:
                    startIdx = 0
                if endIdx > totalPages:
                    endIdx = totalPages
                if startIdx >= totalPages or startIdx > endIdx:
                    print(f"Error: Invalid page range {startPage}-{endPage} for PDF with {totalPages} pages.")
                    return None
                
                writer = PdfWriter()
                for pageNum in range(startIdx, endIdx):
                    writer.add_page(reader.pages[pageNum])
                
                # Write to a temporary file
                fd, tempPdfPath = tempfile.mkstemp(suffix=".pdf", prefix="sliced_")
                os.close(fd)
                
                with open(tempPdfPath, "wb") as tempFile:
                    writer.write(tempFile)
                
                actualInputPath = Path(tempPdfPath)
                print(f"Successfully sliced PDF. Temporary file: {tempPdfPath}")

        # Initialize MarkItDown converter
        mdConverter = MarkItDown()
        
        # Perform conversion
        print(f"Converting file: {actualInputPath} -> {outputPath} ...")
        conversionResult = mdConverter.convert(str(actualInputPath))
        
        # Extract markdown content
        markdownText = conversionResult.text_content
        
        # Ensure parent directory of output file exists
        outputPath.parent.mkdir(parents=True, exist_ok=True)
        
        # Write markdown content to the output file
        with open(outputPath, "w", encoding="utf-8") as f:
            f.write(markdownText)
            
        print("Conversion completed successfully!")
        return str(outputPath)
        
    except Exception as conversionError:
        print(f"Error occurred during conversion: {str(conversionError)}")
        return None
    finally:
        # Clean up temporary PDF file if it was created
        if tempPdfPath and os.path.exists(tempPdfPath):
            try:
                os.remove(tempPdfPath)
                print(f"Cleaned up temporary file: {tempPdfPath}")
            except Exception as e:
                print(f"Warning: Failed to delete temporary file {tempPdfPath}: {str(e)}")

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Convert files (PDF, DOCX, etc.) to Markdown with optional PDF page limits.")
    parser.add_argument("input_file", help="Path to the input file.")
    parser.add_argument("output_file", nargs="?", default=None, help="Optional path to the output Markdown file.")
    parser.add_argument("--start", type=int, default=None, help="Optional 1-based start page for PDF slicing (inclusive).")
    parser.add_argument("--end", type=int, default=None, help="Optional 1-based end page for PDF slicing (inclusive).")
    
    args = parser.parse_args()
    
    resultPath = ConvertFileToMarkdown(args.input_file, args.output_file, args.start, args.end)
    if resultPath:
        sys.exit(0)
    else:
        sys.exit(1)