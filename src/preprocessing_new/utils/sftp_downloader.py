"""
SFTP downloader for remote mzML files
"""

import hashlib
import os
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple

import paramiko


class SFTPDownloader:
    """SFTP downloader for remote file access"""

    def __init__(self, host: str, username: str, password: str, timeout: int = 30):
        self.host = host
        self.username = username
        self.password = password
        self.timeout = timeout
        self.ssh = None
        self.sftp = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()

    def connect(self):
        """Establish SFTP connection"""
        try:
            self.ssh = paramiko.SSHClient()
            self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            self.ssh.connect(self.host, username=self.username, password=self.password, timeout=self.timeout)
            self.sftp = self.ssh.open_sftp()
            print(f"[SFTP] Connected to {self.host}")
        except Exception as e:
            print(f"[SFTP] Failed to connect: {e}")
            raise

    def disconnect(self):
        """Close SFTP connection"""
        if self.sftp:
            try:
                self.sftp.close()
            except:
                pass
        if self.ssh:
            try:
                self.ssh.close()
            except:
                pass
        print(f"[SFTP] Disconnected from {self.host}")

    def calculate_file_hash(self, file_path: str, chunk_size: int = 8192) -> Optional[str]:
        """Calculate MD5 hash of a file"""
        hash_md5 = hashlib.md5()
        try:
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(chunk_size), b""):
                    hash_md5.update(chunk)
            return hash_md5.hexdigest()
        except Exception as e:
            print(f"[SFTP] Failed to calculate hash for {file_path}: {e}")
            return None

    def files_are_identical(self, remote_file: str, local_file: str) -> bool:
        """Check if remote and local files are identical"""
        try:
            # Remote file info
            remote_stat = self.sftp.stat(remote_file)
            remote_size = remote_stat.st_size
            remote_mtime = remote_stat.st_mtime

            # Local file info
            if not os.path.exists(local_file):
                return False

            local_stat = os.stat(local_file)
            local_size = local_stat.st_size
            local_mtime = local_stat.st_mtime

            # 1. Size comparison
            if local_size != remote_size:
                return False

            # 2. Modification time comparison (allow 1 second difference)
            if abs(local_mtime - remote_mtime) > 1:
                return False

            # 3. Hash comparison for small files (< 100MB)
            if remote_size < 100 * 1024 * 1024:
                local_hash = self.calculate_file_hash(local_file)

                # Download remote file temporarily for hash comparison
                try:
                    temp_file = local_file + ".temp_hash"
                    self.sftp.get(remote_file, temp_file)
                    remote_hash = self.calculate_file_hash(temp_file)
                    os.remove(temp_file)

                    if remote_hash and local_hash and remote_hash != local_hash:
                        return False
                except Exception as e:
                    print(f"[SFTP] Hash comparison failed for {remote_file}: {e}")
                    # Continue with size/time comparison only

            return True

        except Exception as e:
            print(f"[SFTP] File comparison failed for {remote_file}: {e}")
            return False

    def download_file(self, remote_file: str, local_file: str) -> bool:
        """Download a single file with duplicate prevention"""
        try:
            # Remote file info
            remote_stat = self.sftp.stat(remote_file)
            remote_size = remote_stat.st_size
            file_size_mb = remote_size / 1024 / 1024

            # Check if file already exists and is identical
            if os.path.exists(local_file):
                if self.files_are_identical(remote_file, local_file):
                    print(f"    ⏭️  Skipped: {os.path.basename(remote_file)} ({file_size_mb:.2f} MB) - already exists")
                    return True
                else:
                    print(
                        f"    🔄 Re-downloading: {os.path.basename(remote_file)} ({file_size_mb:.2f} MB) - file changed"
                    )
            else:
                print(f"    📥 Downloading: {os.path.basename(remote_file)} ({file_size_mb:.2f} MB)")

            # Create local directory
            local_dir = os.path.dirname(local_file)
            if local_dir and not os.path.exists(local_dir):
                os.makedirs(local_dir, exist_ok=True)

            # Download file
            self.sftp.get(remote_file, local_file)

            # Verify download
            if os.path.exists(local_file):
                local_size = os.path.getsize(local_file)
                if local_size != remote_size:
                    print(
                        f"    ⚠️  Warning: {os.path.basename(remote_file)} size mismatch (remote: {remote_size}, local: {local_size})"
                    )
                    os.remove(local_file)
                    return False

            print(f"    ✅ Completed: {os.path.basename(remote_file)}")
            return True

        except Exception as e:
            print(f"    ❌ Failed: {os.path.basename(remote_file)} - {e}")
            return False

    def list_directory(self, remote_dir: str) -> List[Tuple[str, bool, int]]:
        """List directory contents with file info"""
        try:
            files = []
            for item in self.sftp.listdir_attr(remote_dir):
                remote_path = os.path.join(remote_dir, item.filename)
                is_dir = bool(item.st_mode & 0o40000)
                size = item.st_size if not is_dir else 0
                files.append((remote_path, is_dir, size))
            return files
        except Exception as e:
            print(f"[SFTP] Failed to list directory {remote_dir}: {e}")
            return []

    def download_project(self, remote_project_path: str, local_temp_dir: str) -> Optional[str]:
        """Download entire project directory"""
        try:
            project_name = os.path.basename(remote_project_path)
            local_project_path = os.path.join(local_temp_dir, project_name)

            print(f"[SFTP] Downloading project: {project_name}")

            # Get project size
            total_size, file_count = self.get_project_size(remote_project_path)
            total_size_gb = total_size / 1024**3

            print(f"[SFTP] Project size: {file_count} files, {total_size_gb:.2f}GB")

            # Download recursively
            success_count = self._download_recursive(remote_project_path, local_project_path)

            if success_count > 0:
                print(f"[SFTP] Successfully downloaded {success_count}/{file_count} files")
                return local_project_path
            else:
                print(f"[SFTP] No files downloaded successfully")
                return None

        except Exception as e:
            print(f"[SFTP] Failed to download project {remote_project_path}: {e}")
            return None

    def get_project_size(self, remote_project_path: str) -> Tuple[int, int]:
        """Calculate total project size and file count"""
        total_size = 0
        file_count = 0

        def calculate_size(remote_dir):
            nonlocal total_size, file_count
            try:
                for item in self.sftp.listdir_attr(remote_dir):
                    remote_item_path = os.path.join(remote_dir, item.filename)

                    if item.st_mode & 0o40000:  # Directory
                        calculate_size(remote_item_path)
                    else:  # File
                        total_size += item.st_size
                        file_count += 1
            except Exception as e:
                print(f"[SFTP] Error calculating size for {remote_dir}: {e}")

        try:
            calculate_size(remote_project_path)
        except Exception as e:
            print(f"[SFTP] Failed to calculate project size: {e}")
            return 0, 0

        return total_size, file_count

    def _download_recursive(self, remote_dir: str, local_dir: str) -> int:
        """Recursively download directory contents"""
        success_count = 0

        try:
            os.makedirs(local_dir, exist_ok=True)

            for item in self.sftp.listdir_attr(remote_dir):
                remote_item_path = os.path.join(remote_dir, item.filename)
                local_item_path = os.path.join(local_dir, item.filename)

                if item.st_mode & 0o40000:  # Directory
                    success_count += self._download_recursive(remote_item_path, local_item_path)
                else:  # File
                    if self.download_file(remote_item_path, local_item_path):
                        success_count += 1

        except Exception as e:
            print(f"[SFTP] Error in recursive download for {remote_dir}: {e}")

        return success_count


def download_project_from_sftp(
    host: str, username: str, password: str, remote_project_path: str, temp_dir: Optional[str] = None
) -> Optional[str]:
    """
    Convenience function to download a project from SFTP

    Returns:
        local_project_path: Path to downloaded project, or None if failed
    """
    if temp_dir is None:
        temp_dir = tempfile.gettempdir()

    try:
        with SFTPDownloader(host, username, password) as downloader:
            return downloader.download_project(remote_project_path, temp_dir)
    except Exception as e:
        print(f"[SFTP] Failed to download project: {e}")
        return None
