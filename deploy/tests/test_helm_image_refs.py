import pathlib
import subprocess
import unittest
import yaml

CHART = pathlib.Path(__file__).resolve().parents[1]/'helm'
OP = 'registry.example.test/product/operator@sha256:'+'a'*64
TOOLS = 'registry.example.test/product/tools@sha256:'+'b'*64


def render(*args):
    return subprocess.run(['helm','template','platform',str(CHART),'-n','dbaas-system',*args],capture_output=True,text=True)


def refs(text):
    found=[]
    def visit(value):
        if isinstance(value,dict):
            if value.get('name')=='KUBEBLOCKS_TOOLS_IMAGE' and isinstance(value.get('value'),str): found.append(value['value'])
            for k,v in value.items():
                if k=='image' and isinstance(v,str): found.append(v)
                visit(v)
        elif isinstance(value,list):
            for v in value: visit(v)
    for obj in yaml.safe_load_all(text): visit(obj)
    return found


class ImageReferences(unittest.TestCase):
    def test_old_shared_tag_still_drives_both(self):
        r=render('--set-string','image.tag=old-v1');self.assertEqual(r.returncode,0,r.stderr)
        images=refs(r.stdout)
        self.assertTrue(any('/apecloud/kubeblocks:old-v1' in v for v in images))
        self.assertTrue(any('/apecloud/kubeblocks-tools:old-v1' in v for v in images))

    def test_independent_immutable_refs_replace_all_image_paths(self):
        r=render('--set-string','image.operatorRef='+OP,'--set-string','image.tools.ref='+TOOLS)
        self.assertEqual(r.returncode,0,r.stderr)
        images=refs(r.stdout)
        self.assertIn(OP,images);self.assertGreaterEqual(images.count(TOOLS),4)
        self.assertFalse(any('/apecloud/kubeblocks-tools:' in v for v in images))

    def test_hooks_use_tools_digest(self):
        r=render('--is-upgrade','--set','webhooks.conversionEnabled=true','--set','keepAddons=false',
                 '--set-string','image.operatorRef='+OP,'--set-string','image.tools.ref='+TOOLS)
        self.assertEqual(r.returncode,0,r.stderr)
        jobs={o['metadata']['name']:o for o in yaml.safe_load_all(r.stdout) if o and o.get('kind')=='Job'}
        self.assertTrue({'platform-upgrade-hook-job','platform-crd-patch','platform-addon-removal'} <= set(jobs))
        for job in jobs.values(): self.assertEqual(job['spec']['template']['spec']['containers'][0]['image'],TOOLS)

    def test_dataprotection_exclusive_rbac_only_when_enabled(self):
        dp_roles = [('ClusterRole','platform-kubeblocks-dataprotection-exec-worker-role'),
                    ('ClusterRoleBinding','platform-kubeblocks-dataprotection-exec-worker'),
                    ('ClusterRole','platform-kubeblocks-backup-editor-role'),
                    ('ClusterRole','platform-kubeblocks-backuppolicy-editor-role'),
                    ('ClusterRole','platform-kubeblocks-backuppolicytemplate-role'),
                    ('ClusterRole','platform-kubeblocks-restore-editor-role')]
        for upgrade in (False, True):
            for enabled in (True, False):
                args=['--set','dataProtection.enabled='+str(enabled).lower()]
                if upgrade: args.append('--is-upgrade')
                with self.subTest(upgrade=upgrade,enabled=enabled):
                    r=render(*args)
                    self.assertEqual(r.returncode,0,r.stderr)
                    identities={(o['kind'],o['metadata']['name']) for o in yaml.safe_load_all(r.stdout) if o}
                    for obj in dp_roles: self.assertEqual(obj in identities,enabled,obj)
                    self.assertIn(('ClusterRole','platform-kubeblocks-manager-role'),identities)

    def test_fork_chart_version_preserves_upgrade_tools_tag(self):
        meta=yaml.safe_load((CHART/'Chart.yaml').read_text())
        self.assertEqual(str(meta['version']),'1.0.3-dbaas.1')
        self.assertEqual(str(meta['appVersion']),'1.0.2')
        r=render('--is-upgrade');self.assertEqual(r.returncode,0,r.stderr)
        jobs={o['metadata']['name']:o for o in yaml.safe_load_all(r.stdout) if o and o.get('kind')=='Job'}
        image=jobs['platform-upgrade-hook-job']['spec']['template']['spec']['containers'][0]['image']
        self.assertTrue(image.endswith('/apecloud/kubeblocks-tools:1.0.2'),image)

    def test_rejects_malformed_new_refs(self):
        for opt in ('image.operatorRef','image.tools.ref'):
            with self.subTest(option=opt):
                r=render('--set-string',opt+'=registry.example.test/app:latest')
                self.assertNotEqual(r.returncode,0)

if __name__=='__main__': unittest.main(verbosity=2)
