// Build a modern PNG-backed .icns file from a standard macOS .iconset folder.
//
// Usage:
//
//	go run scripts/make-icns.go <AppIcon.iconset> <AppIcon.icns>
package main

import (
	"encoding/binary"
	"fmt"
	"os"
	"path/filepath"
)

type iconChunk struct {
	kind string
	file string
}

var iconChunks = []iconChunk{
	{kind: "icp4", file: "icon_16x16.png"},
	{kind: "icp5", file: "icon_32x32.png"},
	{kind: "icp6", file: "icon_32x32@2x.png"},
	{kind: "ic07", file: "icon_128x128.png"},
	{kind: "ic08", file: "icon_256x256.png"},
	{kind: "ic09", file: "icon_512x512.png"},
	{kind: "ic10", file: "icon_512x512@2x.png"},
}

func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: make-icns <AppIcon.iconset> <AppIcon.icns>")
		os.Exit(2)
	}

	var payloads [][]byte
	totalSize := uint32(8)
	for _, chunk := range iconChunks {
		data, err := os.ReadFile(filepath.Join(os.Args[1], chunk.file))
		if err != nil {
			fmt.Fprintf(os.Stderr, "read %s: %v\n", chunk.file, err)
			os.Exit(1)
		}
		payloads = append(payloads, data)
		totalSize += uint32(8 + len(data))
	}

	output, err := os.Create(os.Args[2])
	if err != nil {
		fmt.Fprintf(os.Stderr, "create output: %v\n", err)
		os.Exit(1)
	}
	defer output.Close()

	output.WriteString("icns")
	binary.Write(output, binary.BigEndian, totalSize)
	for index, chunk := range iconChunks {
		output.WriteString(chunk.kind)
		binary.Write(output, binary.BigEndian, uint32(8+len(payloads[index])))
		output.Write(payloads[index])
	}
}
