import hashlib
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from deploy.nginx_route import ROUTE, ROUTE_V1, plan_route
from deploy import publish, install_cloud


class CloudRelease(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "site.conf"
        self.other = self.root / "unrelated.conf"
        self.other.write_text("server { listen 443 ssl; server_name other.invalid; }")
        self.original = ("server { listen 80; server_name infra.greydan.xin; return 301 https://$host$request_uri; }\n"
                         "server {\n    listen [::]:443 ssl http2;\n    server_name infra.greydan.xin;\n"
                         "    location / { proxy_pass http://127.0.0.1:7444; }\n}\n")
        self.path.write_text(self.original)
        self.dump = "".join(f"# configuration file {p}:\n" for p in (self.path,self.other))

    def test_only_tls_site_and_repeat_is_idempotent(self):
        path, original, next_text = plan_route(self.dump)
        self.assertEqual(path, self.path)
        self.assertEqual(next_text.replace(ROUTE, ""), original)
        self.assertGreater(next_text.index(ROUTE), next_text.index("return 301"))
        self.path.write_text(next_text)
        self.assertEqual(plan_route(self.dump), (path,next_text,next_text))
        # Also verify seamless v1 -> v2 in-place upgrade
        v1_text = next_text.replace(ROUTE, ROUTE_V1)
        self.path.write_text(v1_text)
        self.assertEqual(plan_route(self.dump), (path, v1_text, next_text))

    def test_refuses_existing_foreign_location_and_ambiguous_host(self):
        self.path.write_text(self.original.replace("location / {","location /phonelocker/ {"))
        with self.assertRaises(ValueError):
            plan_route(self.dump)
        self.path.write_text(self.original + self.original)
        with self.assertRaises(ValueError):
            plan_route(self.dump)
        self.path.write_text(self.original.replace("infra.greydan.xin","other.invalid"))
        with self.assertRaises(ValueError):
            plan_route(self.dump)

    def test_other_domain_is_untouched_and_its_routes_do_not_conflict(self):
        self.other.write_text("server {listen 443 ssl;server_name other.invalid;location /phonelocker/ {return 404;}}")
        self.assertEqual(plan_route(self.dump)[0],self.path)
        self.path.write_text(self.original.replace("infra.greydan.xin;", "infra.greydan.xin other.invalid;"))
        with self.assertRaisesRegex(ValueError, "其他域名"):
            plan_route(self.dump)

    def test_included_location_is_checked_in_target(self):
        fragment = self.root / "locations.conf"
        fragment.write_text('location = "/phonelocker" {return 200;}')
        self.path.write_text(self.original.replace("    location /",f"    include {fragment};\n    location /"))
        with self.assertRaisesRegex(ValueError,"同名路由"):
            plan_route(self.dump + f"# configuration file {fragment}:\n")

    def test_archive_manifest_secret_exclusion_and_reproducibility(self):
        one, two = self.root / "1.tgz", self.root / "2.tgz"
        publish.build(one)
        publish.build(two)
        self.assertEqual(one.read_bytes(), two.read_bytes())
        with tarfile.open(one) as tar:
            items = tar.getmembers()
            names = [m.name for m in items]
            self.assertTrue(all(m.isfile() and m.name.startswith("app/") for m in items))
            self.assertFalse(any(n.endswith((".sqlite3",".pem","password.txt")) for n in names))
            manifest = json.load(tar.extractfile("app/files.json"))
            self.assertEqual(set(names),{"app/files.json", *("app/"+i for i in manifest)})
            for n,h in manifest.items():
                self.assertEqual(hashlib.sha256(tar.extractfile("app/"+n).read()).hexdigest(),h)

    def test_nginx_recovery_failure_still_undoes_first_install(self):
        staged = self.root / "staged"
        staged.mkdir()
        unit = self.root / "phonelocker.service"
        cmds = []
        def execute(*args):
            cmds.append(args)
            if args == ("nginx","-t"):
                raise RuntimeError("test nginx reload failure")
        with ExitStack() as scope:
            for attr, value in (("BASE",self.root),("UNIT",unit),("run",execute),
                                ("write_atomic",lambda path,data,*rest:path.write_bytes(data)),
                                ("check_ready",lambda:None)):
                scope.enter_context(patch.object(install_cloud,attr,value))
            scope.enter_context(patch.object(install_cloud.subprocess,"run")).return_value.returncode = 3
            with self.assertRaisesRegex(RuntimeError,"回滚需检查"):
                install_cloud.activate(staged,None,self.path,self.original,self.original+ROUTE,False,b"unit")
        self.assertFalse(unit.exists())
        self.assertFalse((self.root / "current").is_symlink())
        self.assertEqual(self.path.read_text(),self.original)
        self.assertIn(("systemctl","stop","phonelocker.service"),cmds)

    def test_persist_same_local_password_without_printing_or_rotating(self):
        original = self.root / "source"
        original.write_text("example-only-testing\n")
        original.chmod(0o600)
        persist = self.root / "user"
        with patch.object(publish,"PERSIST",persist), patch.object(publish,"LOCAL_SEED",original), patch.dict(
                sys.modules, seed_demo=__import__("deploy.seed_demo",fromlist=["private_file"])):
            key = publish.choose_secret(None)
            self.assertEqual(key.read_bytes(), original.read_bytes())
            self.assertEqual(key.stat().st_mode & 0o777,0o600)
            self.assertEqual(publish.choose_secret(original),key)
            original.write_text("second-test-secret\n")
            with self.assertRaises(ValueError):
                publish.choose_secret(original)
