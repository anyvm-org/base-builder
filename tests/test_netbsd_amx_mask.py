import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build

QEMU = "/q/qemu-system-x86_64"
AFFECTED = ("8.0", "8.1", "8.2", "9.0", "9.1", "9.2", "9.3", "9.4", "10.0",
            "10.1")
HOST_CPU = "host,kvm=on,l3-cache=on,+hypervisor,migratable=no,+invtsc"


class NetbsdAmxMaskTests(unittest.TestCase):
    def mask(self, osname, release, ver):
        """Returns (netbsd_amx_mask() result, QEMU binaries it probed)."""
        probed = []

        def fake_version(qemu_bin):
            probed.append(qemu_bin)
            return ver

        with mock.patch.object(build, "qemu_version", fake_version), \
                mock.patch.object(build, "resolve_qemu_bin", lambda: QEMU):
            return build.netbsd_amx_mask(osname, release), probed

    def test_affected_releases_are_masked(self):
        self.assertEqual(build.NETBSD_AMX_XSAVE_RELEASES, AFFECTED)
        for rel in AFFECTED:
            with self.subTest(rel=rel):
                self.assertEqual(self.mask("netbsd", rel, (8, 2)),
                                 (",-amx-tile", [QEMU]))

    def test_qemu_7_0_is_the_floor(self):
        self.assertEqual(self.mask("netbsd", "10.1", (7, 0))[0], ",-amx-tile")
        self.assertEqual(self.mask("netbsd", "10.1", (6, 2))[0], "")

    def test_unknown_qemu_version_is_not_masked(self):
        self.assertEqual(self.mask("netbsd", "10.1", None), ("", [QEMU]))

    def test_fixed_releases_do_not_probe(self):
        for rel in ("9.5", "10.2", "11.0", "11.1", "12.0", "10.1-aarch64",
                    "10.1,-amx-tile=on", " 10.1", ""):
            with self.subTest(rel=rel):
                self.assertEqual(self.mask("netbsd", rel, (8, 2)), ("", []))

    def test_other_guests_do_not_probe(self):
        for osname in ("freebsd", "openbsd", "dragonflybsd", ""):
            with self.subTest(osname=osname):
                self.assertEqual(self.mask(osname, "10.1", (8, 2)), ("", []))


class BuildQemuArgsAmxTests(unittest.TestCase):
    """The mask reaches the KVM -cpu string built by build_qemu_args()."""

    def cpu_for(self, release, cpu_model="", arch="x86_64", accel="kvm",
                nested_amd=False):
        """Returns (-cpu value, QEMU binaries whose version was probed)."""
        # Start from an environment with no inherited VM_* setting (an
        # exported VM_QEMU_BIN would redirect the version probe).
        envs = {k: v for k, v in os.environ.items() if not k.startswith("VM_")}
        envs.update({"VM_OS_NAME": "netbsd", "VM_RELEASE": release,
                     "VM_ARCH": arch, "VM_ACCEL": accel,
                     "VM_CPU_MODEL": cpu_model})
        probed = []

        def fake_version(qemu_bin):
            probed.append(os.path.splitext(os.path.basename(qemu_bin))[0])
            return (8, 2)

        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "build"))
            os.makedirs(os.path.join(tmp, "output"))
            os.chdir(tmp)
            try:
                with mock.patch.dict(os.environ, envs, clear=True), \
                        mock.patch.object(build, "qemu_version", fake_version), \
                        mock.patch.object(build, "host_nested_amd_with_avx512",
                                          lambda: nested_amd):
                    argv = build.build_qemu_args()
            finally:
                os.chdir(old_cwd)
        return argv[argv.index("-cpu") + 1], probed

    def test_affected_release_gets_mask(self):
        self.assertEqual(self.cpu_for("10.1")[0], HOST_CPU + ",-amx-tile,pmu=off")

    def test_fixed_release_keeps_plain_host(self):
        self.assertEqual(self.cpu_for("10.2")[0], HOST_CPU + ",pmu=off")

    def test_cpu_model_pin_wins(self):
        self.assertEqual(self.cpu_for("10.1", "qemu64"), ("qemu64,pmu=off", []))

    def test_i386_probes_its_own_qemu(self):
        cpu, probed = self.cpu_for("10.1", arch="i386")
        self.assertEqual(cpu, HOST_CPU + ",-amx-tile,pmu=off")
        self.assertIn("qemu-system-i386", probed)

    def test_mask_follows_nested_amd_avx512_mask(self):
        cpu = self.cpu_for("10.1", nested_amd=True)[0]
        self.assertTrue(cpu.startswith(HOST_CPU + ",-avx512f,"), cpu)
        self.assertTrue(cpu.endswith(",-avx512-vp2intersect,-amx-tile,pmu=off"), cpu)

    def test_tcg_has_no_mask(self):
        cpu = self.cpu_for("10.1", accel="tcg")[0]
        self.assertNotIn("amx", cpu)
        self.assertFalse(cpu.startswith("host"), cpu)


if __name__ == "__main__":
    unittest.main()
