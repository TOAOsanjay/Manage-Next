"""Exercise persisted state and the API-success/client-interrupted boundary without a cloud."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import onboard


class RecoveryTest(unittest.TestCase):
    def test_interrupted_success_cannot_silently_duplicate_or_leak_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            info = {'name': 'mn-test', 'provider': 'local-vm', 'port': 22}
            (wd / 'installation.json').write_text(json.dumps(info))
            (wd / 'terraform.tfvars.json').write_text(json.dumps(dict(region='local', size='existing', admin_cidr='127.0.0.1/32')))
            (wd / 'main.tf').write_text('''
variable "region" { type = string }
variable "size" { type = string }
variable "admin_cidr" { type = string }
resource "terraform_data" "node" {
  provisioner "local-exec" { command = "mkdir node" }
  provisioner "local-exec" {
    when    = destroy
    command = "rmdir node"
  }
}
output "id" { value = terraform_data.node.id }
''')
            (wd / 'profile').mkdir()
            (wd / 'profile/plan').symlink_to('/bin/true')
            (wd / 'phase').write_text('new')
            real_tofu = onboard.tofu

            def interrupted(*args, **kwargs):
                result = real_tofu(*args, **kwargs)
                if args[1] == 'apply':
                    raise KeyboardInterrupt
                return result

            def cli(action, answer=''):
                return subprocess.run([sys.executable, onboard.__file__, '--state', str(wd), action],
                                      text=True, input=answer + '\n', capture_output=True)

            deploy = onboard.message('approve_deploy', name='mn-test')
            destroy = onboard.message('approve_destroy', name='mn-test')
            with patch.object(onboard, 'tofu', interrupted), patch('builtins.input', return_value=deploy), self.assertRaises(KeyboardInterrupt):
                onboard.provision(wd, info, 'new', 'deploy')
            self.assertTrue((wd / 'node').is_dir())
            self.assertEqual((wd / 'phase').read_text(), 'uncertain')
            resource_id = real_tofu(wd, 'output', '-raw', 'id', capture=True)
            for action, answer in [('deploy', deploy), ('destroy', destroy)]:
                rejected = cli(action, answer)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn(onboard.message('uncertain'), rejected.stderr)
            self.assertNotEqual(cli('reconcile', 'NO').returncode, 0)
            cli('reconcile', onboard.message('approve_inventory', name='mn-test')).check_returncode()
            cli('deploy', deploy).check_returncode()
            self.assertEqual(real_tofu(wd, 'output', '-raw', 'id', capture=True), resource_id)
            self.assertNotEqual(cli('destroy', 'NO').returncode, 0)
            self.assertTrue((wd / 'node').exists())
            cli('destroy', destroy).check_returncode()
            self.assertFalse((wd / 'node').exists())
            self.assertEqual(real_tofu(wd, 'state', 'list', capture=True), b'')


if __name__ == '__main__':
    unittest.main()
