// Bridging header for Swift↔Rust interop.
#ifndef UNARCHIVER_BRIDGE_H
#define UNARCHIVER_BRIDGE_H

#include <stdint.h>

// Open an archive, returns JSON string (caller must free with unarchiver_free_string).
// JSON: { "type": "zip", "name": "archive.zip",
//   "members": [{"name":"...","size":123,"is_dir":false,"packed_size":45,"modified":0,
//                "created":null,"accessed":null,"crc":0,"encrypted":false,"method":"Deflate",
//                "attributes":"-rw-r--r--","comment":null,"host_os":null}] }
char *unarchiver_open(const char *path);

// Free a C string previously returned by unarchiver_open.
void unarchiver_free_string(char *ptr);

// Extract a single member to a temp directory. Returns path to extracted file,
// or null on error (including wrong/missing password for an encrypted member).
// `password` is null for "no password"; non-null for an attempted password.
// Caller must free the returned string with unarchiver_free_string.
char *unarchiver_extract_to_temp(const char *member_name, const char *password);

// Extract specific members by JSON array of names: ["file1.txt","dir/file2.txt"]
// Returns 0 on success, -1 on error.
int unarchiver_extract_members(const char *members_json, const char *output_dir, const char *password);

// Extract all members. Returns 0 on success, -1 on error.
int unarchiver_extract_all(const char *output_dir, const char *password);

#endif /* UNARCHIVER_BRIDGE_H */