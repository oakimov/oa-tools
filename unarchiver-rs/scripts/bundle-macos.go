// Build and package unarchiver as a macOS .app bundle, optionally a .dmg.
//
// Usage:
//
//	go run scripts/bundle-macos.go              # build + .app
//	go run scripts/bundle-macos.go --dmg         # build + .app + .dmg
//	go run scripts/bundle-macos.go --skip-build  # re-package from existing binary
package main

import (
	"flag"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

var (
	appName       = "Unarchiver"
	binaryName    = "unarchiver-macos"
	projectRoot   = func() string { dir, _ := os.Getwd(); return dir }()
	macosDirPath  = filepath.Join(projectRoot, "unarchiver-macos")
	buildDir      = filepath.Join(macosDirPath, "target", "release")
	appBundle     = filepath.Join(buildDir, appName+".app")
	contents      = filepath.Join(appBundle, "Contents")
	macosDir      = filepath.Join(contents, "MacOS")
	frameworksDir = filepath.Join(contents, "Frameworks")
	resourcesDir  = filepath.Join(contents, "Resources")
	assetsDir     = filepath.Join(projectRoot, "assets")
	entitlements  = filepath.Join(macosDirPath, "unarchiver.entitlements")
	infoPlist     = filepath.Join(macosDirPath, "Info.plist")
)

func main() {
	buildDmg := flag.Bool("dmg", false, "Create .dmg installer in addition to .app")
	skipBuild := flag.Bool("skip-build", false, "Skip cargo build, re-package from existing binary")
	flag.Parse()

	if !*skipBuild {
		fmt.Println("==> Building release binary...")
		run("cargo", "build", "--release", "--manifest-path",
			filepath.Join(macosDirPath, "Cargo.toml"))
	}

	fmt.Println("==> Bundling", appName+".app")
	os.RemoveAll(appBundle)
	os.MkdirAll(macosDir, 0755)
	os.MkdirAll(frameworksDir, 0755)
	os.MkdirAll(resourcesDir, 0755)

	bundledExecutable := filepath.Join(macosDir, appName)
	copyFile(filepath.Join(buildDir, binaryName), bundledExecutable)
	copyFile(infoPlist, filepath.Join(contents, "Info.plist"))

	// Copy icon if present
	if _, err := os.Stat(filepath.Join(assetsDir, "AppIcon.icns")); err == nil {
		copyFile(filepath.Join(assetsDir, "AppIcon.icns"), filepath.Join(resourcesDir, "AppIcon.icns"))
	} else {
		fmt.Println("  [warn] AppIcon.icns not found in assets/, skipping")
	}

	// Sign the binary and bundle
	signIdentity := os.Getenv("SIGN_IDENTITY")
	if signIdentity == "" {
		signIdentity = "-" // ad-hoc
	}
	fmt.Println("==> Signing (identity:", signIdentity, ")...")
	bundleExternalLibraries(bundledExecutable, signIdentity)
	signCode(bundledExecutable, signIdentity, true)
	signCode(appBundle, signIdentity, true)

	fmt.Println("==> Created", appBundle)

	if *buildDmg {
		dmgPath := filepath.Join(buildDir, appName+".dmg")
		fmt.Println("==> Creating", dmgPath, "...")
		os.Remove(dmgPath)

		staging, err := os.MkdirTemp("", "unarchiver-dmg-*")
		if err != nil {
			fmt.Fprintf(os.Stderr, "staging dir: %v\n", err)
			os.Exit(1)
		}
		defer os.RemoveAll(staging)

		// Copy .app into staging
		run("cp", "-R", appBundle, staging)
		// Symlink /Applications for drag-and-drop install
		os.Symlink("/Applications", filepath.Join(staging, "Applications"))

		run("hdiutil", "create", "-fs", "HFS+", "-srcfolder", staging,
			"-volname", appName, dmgPath, "-format", "UDZO", "-ov")
		fmt.Println("==> Created", dmgPath)
	}

	fmt.Println("==> Done")
}

// Copy non-system dynamic libraries beside the executable and rewrite their
// load paths so the signed app does not depend on the build machine.
func bundleExternalLibraries(executable, signIdentity string) {
	output, err := exec.Command("otool", "-L", executable).Output()
	if err != nil {
		fmt.Fprintf(os.Stderr, "inspect dynamic libraries: %v\n", err)
		os.Exit(1)
	}
	for _, line := range strings.Split(string(output), "\n")[1:] {
		fields := strings.Fields(line)
		if len(fields) == 0 {
			continue
		}
		source := fields[0]
		if !filepath.IsAbs(source) ||
			strings.HasPrefix(source, "/System/") ||
			strings.HasPrefix(source, "/usr/lib/") {
			continue
		}
		name := filepath.Base(source)
		destination := filepath.Join(frameworksDir, name)
		fmt.Println("  Embedding", source)
		copyFile(source, destination)
		run("install_name_tool", "-change", source,
			"@executable_path/../Frameworks/"+name, executable)
		signCode(destination, signIdentity, false)
	}
}

func signCode(path, identity string, includeEntitlements bool) {
	args := []string{"--force", "--sign", identity}
	// Hardened runtime library validation requires embedded libraries to share
	// a real signing team. Ad-hoc local builds have no team, so leave runtime
	// hardening for builds signed with SIGN_IDENTITY.
	if identity != "-" {
		args = append(args, "--options", "runtime")
	}
	if includeEntitlements {
		args = append(args, "--entitlements", entitlements)
	}
	run("codesign", append(args, path)...)
}

func run(name string, args ...string) {
	cmd := exec.Command(name, args...)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.Dir = projectRoot
	if err := cmd.Run(); err != nil {
		cmdStr := name + " " + strings.Join(args, " ")
		fmt.Fprintf(os.Stderr, "%s: %v\n", cmdStr, err)
		os.Exit(1)
	}
}

func copyFile(src, dst string) {
	data, err := os.ReadFile(src)
	if err != nil {
		fmt.Fprintf(os.Stderr, "copy %s → %s: %v\n", src, dst, err)
		os.Exit(1)
	}
	if err := os.WriteFile(dst, data, 0755); err != nil {
		fmt.Fprintf(os.Stderr, "write %s: %v\n", dst, err)
		os.Exit(1)
	}
}
