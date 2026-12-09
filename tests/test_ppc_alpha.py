"""NetBSD/macppc (powerpc) and NetBSD/alpha build paths: the direct-boot
kernel download, the alpha run-boot argv, the alpha guest-profile limits and
the host package install for both arches."""
import gzip
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build


def clean_env(**extra):
    """os.environ without any VM_* variable, plus the given ones."""
    e = dict((k, v) for k, v in os.environ.items() if not k.startswith("VM_"))
    e.update(extra)
    return e


class LogCapture(object):
    def __init__(self):
        self.lines = []

    def __call__(self, msg):
        self.lines.append(str(msg))

    def has(self, text):
        return any(text in l for l in self.lines)


class InTempDir(unittest.TestCase):
    """Runs each test in a fresh directory holding an empty WORKDIR."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)
        os.mkdir(build.WORKDIR)
        self.log = LogCapture()
        p = mock.patch.object(build, "log", self.log)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.tmp.cleanup()

    def workdir_files(self):
        return sorted(os.listdir(build.WORKDIR))

    def assert_only_part_files(self):
        # A cut download or gunzip may leave its .part files behind, which
        # the next fetch overwrites, but nothing a later fetch would reuse.
        self.assertEqual([f for f in self.workdir_files() if ".part" not in f],
                         [])


class FakeDownload(object):
    """Stands in for build.download: writes payload to the target, or exits
    the build the way the real one does after its retries."""

    def __init__(self, payload=b"", fail=False):
        self.payload = payload
        self.fail = fail
        self.calls = []

    def __call__(self, link=None, fileout=None):
        self.calls.append((link, fileout))
        with open(fileout, "wb") as f:
            f.write(self.payload[:len(self.payload) // 2] if self.fail
                    else self.payload)
        if self.fail:
            sys.exit(1)
        return 0


ALPHA_ENV = {"VM_OS_NAME": "netbsd", "VM_RELEASE": "11.1", "VM_ARCH": "alpha"}


def kname(link, what="run", release="11.1"):
    """The WORKDIR file name _fetch_kernel() gives this URL's kernel."""
    return "netbsd-%s-alpha-kernel-%s-%s" % (
        release, what, hashlib.sha256(link.encode("utf-8")).hexdigest()[:12])


class FetchKernelTest(InTempDir):

    def fetch(self, link, what, dl, **envs):
        e = dict(ALPHA_ENV)
        e.update(envs)
        with mock.patch.dict(os.environ, clean_env(**e), clear=True),                 mock.patch.object(build, "download", dl):
            return build._fetch_kernel(link, what)

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_plain_link_is_named_after_release_arch_and_url(self):
        dl = FakeDownload(b"KERNEL")
        out = self.fetch("https://x/netbsd-GENERIC", "run", dl)
        self.assertEqual(out, os.path.join(build.WORKDIR,
                                           kname("https://x/netbsd-GENERIC")))
        self.assertEqual(self.read(out), b"KERNEL")
        self.assertEqual(dl.calls, [("https://x/netbsd-GENERIC", out + ".part")])
        self.assertEqual(self.workdir_files(), [kname("https://x/netbsd-GENERIC")])

    def test_gz_link_is_gunzipped_through_part_files(self):
        dl = FakeDownload(gzip.compress(b"INSTALL-KERNEL"))
        out = self.fetch("https://x/netbsd.gz", "install", dl)
        self.assertEqual(out, os.path.join(
            build.WORKDIR, kname("https://x/netbsd.gz", "install")))
        self.assertEqual(self.read(out), b"INSTALL-KERNEL")
        self.assertEqual(dl.calls, [("https://x/netbsd.gz", out + ".part.gz")])
        self.assertEqual(self.workdir_files(),
                         [kname("https://x/netbsd.gz", "install")])

    def test_existing_kernel_is_reused(self):
        out = os.path.join(build.WORKDIR, kname("https://x/k"))
        with open(out, "wb") as f:
            f.write(b"CACHED")
        dl = FakeDownload(b"NEW")
        self.assertEqual(self.fetch("https://x/k", "run", dl), out)
        self.assertEqual(dl.calls, [])
        self.assertEqual(self.read(out), b"CACHED")

    def test_kernel_of_another_release_is_not_reused(self):
        self.fetch("https://x/k", "run", FakeDownload(b"K110"), VM_RELEASE="11.0")
        dl = FakeDownload(b"K111")
        out = self.fetch("https://x/k", "run", dl)
        self.assertEqual(len(dl.calls), 1)
        self.assertEqual(self.read(out), b"K111")
        self.assertEqual(self.workdir_files(),
                         sorted([kname("https://x/k", release="11.0"),
                                 kname("https://x/k")]))

    def test_kernel_of_another_url_is_not_reused(self):
        self.assertEqual(self.read(self.fetch(
            "https://x/kernel-a", "run", FakeDownload(b"FIRST"))), b"FIRST")
        dl = FakeDownload(b"SECOND")
        out = self.fetch("https://x/kernel-b", "run", dl)
        self.assertEqual(len(dl.calls), 1)
        self.assertEqual(self.read(out), b"SECOND")

    def test_cut_download_leaves_no_kernel_to_reuse(self):
        with self.assertRaises(SystemExit):
            self.fetch("https://x/k", "run", FakeDownload(b"KERNEL", fail=True))
        self.assert_only_part_files()
        dl = FakeDownload(b"KERNEL")
        out = self.fetch("https://x/k", "run", dl)
        self.assertEqual(len(dl.calls), 1)
        self.assertEqual(self.read(out), b"KERNEL")

    def test_cut_gz_download_leaves_no_kernel_to_reuse(self):
        with self.assertRaises(SystemExit):
            self.fetch("https://x/k.gz", "run",
                       FakeDownload(gzip.compress(b"KERNEL"), fail=True))
        self.assert_only_part_files()

    def test_corrupt_gz_leaves_no_kernel_to_reuse(self):
        with self.assertRaises((OSError, EOFError)):
            self.fetch("https://x/k.gz", "run", FakeDownload(b"not gzip data"))
        self.assert_only_part_files()
        dl = FakeDownload(gzip.compress(b"KERNEL"))
        out = self.fetch("https://x/k.gz", "run", dl)
        self.assertEqual(len(dl.calls), 1)
        self.assertEqual(self.read(out), b"KERNEL")
        self.assertEqual(self.workdir_files(), [kname("https://x/k.gz")])

    def test_truncated_gz_can_be_retried(self):
        payload = b"A" * 2097152
        compressed = gzip.compress(payload)
        with self.assertRaises(EOFError):
            self.fetch("https://x/k.gz", "run", FakeDownload(compressed[:-8]))
        self.assert_only_part_files()
        out = self.fetch("https://x/k.gz", "run", FakeDownload(compressed))
        self.assertEqual(self.read(out), payload)
        self.assertEqual(self.workdir_files(), [kname("https://x/k.gz")])

    def test_empty_kernel_is_fatal_and_not_kept(self):
        for link, body in (("https://x/k.gz", gzip.compress(b"")),
                           ("https://x/k", b"")):
            with self.assertRaises(SystemExit):
                self.fetch(link, "run", FakeDownload(body))
            self.assertTrue(self.log.has("FATAL: the run kernel from %s is empty"
                                         % link))
            self.assertEqual(self.workdir_files(), [])

    def test_missing_link_is_fatal(self):
        dl = FakeDownload(b"K")
        with self.assertRaises(SystemExit):
            self.fetch("", "run", dl)
        self.assertEqual(dl.calls, [])
        self.assertTrue(self.log.has("FATAL: VM_ARCH=alpha needs a run kernel URL"))


class AlphaQemuArgsTest(InTempDir):

    def qemu_args(self, media_kind=None, media_path=None, **envs):
        e = dict(ALPHA_ENV, VM_USE_CONSOLE_BUILD="1", VM_NO_VNC_BUILD="1",
                 VM_KERNEL_LINK="https://x/netbsd-GENERIC.gz",
                 VM_INSTALL_KERNEL_LINK="https://x/netbsd.gz")
        e.update(envs)
        self.fetched = []

        def fake_fetch(link, what):
            self.fetched.append((link, what))
            return "kernel-" + what

        with mock.patch.dict(os.environ, clean_env(**e), clear=True), \
                mock.patch.object(build, "qemu_accel", lambda: "tcg"), \
                mock.patch.object(build, "_fetch_kernel", fake_fetch):
            return build.build_qemu_args(media_kind, media_path)

    def assert_seq(self, argv, seq):
        n = len(seq)
        self.assertTrue(any(argv[i:i + n] == seq
                            for i in range(len(argv) - n + 1)),
                        "%r not in %r" % (seq, argv))

    def test_run_boot_loads_kernel_with_root_append(self):
        argv = self.qemu_args(VM_KERNEL_APPEND="root=/dev/sd0a")
        self.assert_seq(argv, ["-machine", "clipper,graphics=off"])
        self.assert_seq(argv, ["-kernel", "kernel-run",
                               "-append", "root=/dev/sd0a"])
        self.assertEqual(self.fetched, [("https://x/netbsd-GENERIC.gz", "run")])

    def test_disk_is_scsi_and_not_on_the_cmd646(self):
        # NetBSD's cmdide(4) can stop all I/O on wd0 after a FLUSH CACHE, so
        # the disk is sd0 on an mptsas1068 in both boots; only the install
        # CD is on the CMD646.
        # The controller, the qcow2 backend and the disk come as one run, and
        # before the NIC: anyvm.py attaches the disk before it adds the NIC,
        # so the image runs on the PCI slots it was installed on.
        for media in ((None, None), ("cdrom", "netbsd.iso")):
            with self.subTest(media=media[0]):
                argv = self.qemu_args(*media, VM_KERNEL_APPEND="root=/dev/sd0a")
                self.assert_seq(argv, [
                    "-device", "mptsas1068,id=scsi0",
                    "-drive", "file=%s,format=qcow2,if=none,id=disk0"
                    % build.wf("netbsd.qcow2"),
                    "-device", "scsi-hd,drive=disk0,bus=scsi0.0",
                    "-device", "e1000,netdev=net0"])
                drives = [a for a in argv if a.startswith("file=")]
                self.assertEqual([d for d in drives if "if=ide" in d],
                                 [d for d in drives if "media=cdrom" in d])

    def test_run_boot_without_append_is_fatal(self):
        for append in ("", "   "):
            with self.subTest(append=append):
                del self.log.lines[:]
                with self.assertRaises(SystemExit):
                    self.qemu_args(VM_KERNEL_APPEND=append)
                self.assertEqual(self.fetched, [])
                self.assertTrue(self.log.has(
                    "FATAL: VM_ARCH=alpha needs VM_KERNEL_APPEND "
                    "(the root device, e.g. root=/dev/sd0a)"))

    def test_install_boot_uses_only_the_install_append(self):
        argv = self.qemu_args("cdrom", "netbsd.iso",
                              VM_INSTALL_KERNEL_APPEND="-s",
                              VM_KERNEL_APPEND="root=/dev/sd0a")
        self.assert_seq(argv, ["-kernel", "kernel-install", "-append", "-s"])
        self.assertIn("file=netbsd.iso,format=raw,if=ide,index=1,media=cdrom", argv)
        self.assertNotIn("root=/dev/sd0a", argv)

    def test_install_boot_does_not_need_run_append(self):
        argv = self.qemu_args("cdrom", "netbsd.iso", VM_KERNEL_APPEND="")
        self.assert_seq(argv, ["-kernel", "kernel-install"])
        self.assertNotIn("-append", argv)
        self.assertEqual(self.fetched, [("https://x/netbsd.gz", "install")])


class GuestProfileTest(InTempDir):

    def profile(self, **envs):
        with mock.patch.dict(os.environ, clean_env(**envs), clear=True):
            return build.build_guest_profile()

    def test_alpha_stays_one_cpu(self):
        p = self.profile(VM_KERNEL_APPEND="root=/dev/sd0a", **ALPHA_ENV)
        self.assertEqual(p["cpu_cap"], 1)
        self.assertIsNone(p["mem_cap_mb"])
        self.assertEqual(p["kernel_asset"], "netbsd-11.1-alpha-kernel")
        self.assertEqual(p["kernel_append"], "root=/dev/sd0a")
        self.assertEqual(p["disk_if"], "scsi")

    def test_powerpc_stays_one_cpu_256mb(self):
        p = self.profile(VM_OS_NAME="netbsd", VM_RELEASE="11.1",
                         VM_ARCH="powerpc", VM_BIOS="files/openbios-ppc")
        self.assertEqual(p["cpu_cap"], 1)
        self.assertEqual(p["mem_cap_mb"], 256)
        self.assertEqual(p["bios_asset"], "openbios-ppc")
        self.assertEqual(p["prom_env"], ["boot-device=hd:3,\\NETBSD."])


class SetupPackagesTest(InTempDir):

    def setup_calls(self, arch):
        calls = []
        home = os.path.join(self.tmp.name, "home")
        os.mkdir(home)
        with mock.patch.dict(os.environ, clean_env(VM_ARCH=arch), clear=True), \
                mock.patch.object(build, "is_linux", lambda: True), \
                mock.patch.object(build, "_run_loud",
                                  lambda cmd, **kw: calls.append(list(cmd))), \
                mock.patch.object(build, "_sh_loud",
                                  lambda cmd: calls.append(cmd)), \
                mock.patch.object(build.subprocess, "run",
                                  lambda *a, **kw: subprocess.CompletedProcess(
                                      a[0] if a else [], 1, "", "")), \
                mock.patch.object(build, "HOME", home):
            self.assertEqual(build.setup(), 0)
        return calls

    def assert_installs_through_env(self, arch, package):
        calls = self.setup_calls(arch)
        want = ["sudo", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get",
                "install", "-y", "-q", "--no-install-recommends", package]
        self.assertIn(want, calls)
        self.assertFalse([c for c in calls
                          if isinstance(c, list) and c[:2] == ["sudo", "-E"]])

    def test_powerpc_installs_qemu_system_ppc(self):
        self.assert_installs_through_env("powerpc", "qemu-system-ppc")

    def test_alpha_installs_qemu_system_misc(self):
        self.assert_installs_through_env("alpha", "qemu-system-misc")


if __name__ == "__main__":
    unittest.main()
