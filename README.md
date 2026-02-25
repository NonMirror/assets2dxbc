# assets2dxbc
Scan the directory output by AssetRipper and extract dxbc.

# usage
```
usage: assets2dxbc.py [-h] [-o OUTPUT_DIR] [input]

Export all ComputeShader kernel DXBC blobs from AssetRipper output

positional arguments:
  input                 AssetRipper output folder (or a single .asset file)

options:
  -h, --help            show this help message and exit
  -o, --output-dir OUTPUT_DIR
                        Directory for exported .dxbc and summaries (default: <input>/ExtractedKernels)
```
