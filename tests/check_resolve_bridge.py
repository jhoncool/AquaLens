"""Run with the optional MCP interpreter. No Resolve window or project is needed."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

LIB = Path(__file__).resolve().parents[1]/'src/resolve_agent'
sys.path.insert(0,str(LIB))

import transport
import timeline


class BackgroundWindowTests(unittest.TestCase):
    def test_project_manager_only_in_inactive_app_focus(self):
        manager = {'AXRole':'AXWindow','AXTitle':'Project Manager','AXModal':False}
        app = {'AXWindows':[], 'AXMainWindow':None, 'AXFocusedWindow':manager}
        with patch.object(transport.console,'_resolve_pid',return_value=57), \
                patch.object(transport.ax,'available',return_value=True), \
                patch.object(transport.ax,'application',return_value=app), \
                patch.object(transport.console,'_activate') as activate:
            self.assertIs(transport.manager(),manager)
            app['AXFocusedWindow'] = {'AXTitle':'New Project'}
            self.assertIsNone(transport.manager())
            self.assertTrue(transport.titled('New Project'))
            activate.assert_not_called()


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.session = dict(name='AquaLens Auto 0123456789',id='expected')
        self.desktop = Mock()
        self.desktop._resolve_pid.return_value = 57
        self.desktop.is_resolve.return_value = False
        self.entry = {'AXFocused':True,'AXValue':''}
        self.popup = {'AXMinimized':False}
        self.desktop._quiet._console.return_value = (self.popup,self.entry,{})
        self.windows = [dict(AXTitle=self.session['name'],AXSubrole='AXStandardWindow')]
        for target in (patch.object(transport,'console',self.desktop),
                       patch.object(transport,'state',return_value=self.session),
                       patch.object(transport,'screen_locked',return_value=False),
                       patch.object(transport,'windows',return_value=self.windows),
                       patch.object(transport.ax,'available',return_value=True)):
            target.start()
            self.addCleanup(target.stop)

    def test_quiet_attach_never_starts_or_activates_anything(self):
        with patch.object(transport.subprocess,'run') as launch:
            self.assertEqual(transport.connect(False),'warm')
            self.entry['AXFocused'] = False
            with self.assertRaises(RuntimeError):
                transport.connect(False)
            launch.assert_not_called()
        self.desktop._activate.assert_not_called()
        self.desktop._quiet.open_window.assert_not_called()

    def test_locked_or_busy_never_executes(self):
        with patch.object(transport,'screen_locked',return_value=True):
            with self.assertRaises(RuntimeError):
                transport.connect(True)
            with self.assertRaises(RuntimeError):
                transport.execute('return {}')
        self.desktop.is_resolve.return_value = True
        with self.assertRaises(RuntimeError):
            transport.connect(True)
        self.desktop._activate.assert_not_called()
        self.desktop.exec_lua.assert_not_called()

    def test_no_accessibility_permission_does_not_prompt_or_open_resolve(self):
        with patch.object(transport.ax,'available',return_value=False), \
             patch.object(transport.subprocess,'run') as launch:
            for start in (True,False):
                with self.assertRaisesRegex(RuntimeError, 'Accessibility permission'):
                    transport.connect(start)
            launch.assert_not_called()
        self.desktop._activate.assert_not_called()
        self.desktop._quiet.open_window.assert_not_called()

    def test_no_touching_another_project_modal_minimised_or_nonempty_console(self):
        for node,key,value in [(self.windows[0],'AXTitle','Someone else'),
                               (self.windows[0],'AXModal',True),
                               (self.popup,'AXMinimized',True),
                               (self.entry,'AXValue','work in progress')]:
            with self.subTest(key=key),patch.dict(node,{key:value}):
                self.assertFalse(transport.ready())
                with self.assertRaises(RuntimeError):
                    transport.execute('return {}')
        self.desktop.exec_lua.assert_not_called()

    def test_identity_checked_in_resolve_before_command(self):
        self.desktop.lua_string.side_effect = json.dumps
        self.desktop.exec_lua.return_value.result_truncated = False
        self.desktop.exec_lua.return_value.ok = True
        transport.execute('return {ok=true}')
        code = self.desktop.exec_lua.call_args.args[0]
        self.assertIn('assert(p:GetName()=="AquaLens Auto 0123456789")',code)
        self.assertIn('assert(p:GetUniqueId()=="expected")',code)
        self.assertTrue(code.endswith('return {ok=true}'))
        self.desktop._activate.assert_not_called()


class TimelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        (self.work/'media').mkdir()
        for layer in ('base','raw'):
            (self.work/'media'/f'0123456789-001-{layer}.mov').touch()
        self.clip = dict(frames=90,samples=[12,44,73],mix=[.05,.03,1.1],cdl=[1.,1.,1.,0.,1.])
        self.write()

    def write(self):
        data = dict(run='0123456789',clips=[self.clip])
        (self.work/'job.json').write_text(json.dumps(data))

    def test_assemble_uses_only_validated_choices(self):
        with patch.object(timeline,'execute') as run:
            (self.work/'choices.json').write_text(json.dumps(dict(choices=['C'])))
            timeline.assemble(self.work,'D')
            self.assertIn('{90,"C",0.05000,0.03000,1.10000',run.call_args.args[0])
            for choice in ([],['D'],['select *'],['A','B']):
                (self.work/'choices.json').write_text(json.dumps(dict(choices=choice)))
                with self.assertRaises(ValueError):
                    timeline.assemble(self.work,'D')
            self.assertEqual(run.call_count,1)

    def test_invalid_samples_and_recipes_fail_before_console(self):
        with patch.object(timeline,'execute') as run:
            for key,value in [('samples',[90]),('frames',True),('mix',[.5,.5,.5]),
                              ('cdl',[.9,1.,1.,3.,1.]),('cdl',[1.,1.,1.,0.,float('nan')])]:
                with self.subTest(key=key),patch.dict(self.clip,{key:value}):
                    self.write()
                    with self.assertRaises(ValueError):
                        timeline.proofs(self.work,'A')
            run.assert_not_called()

    def test_partial_refinement_keeps_original_source_numbers(self):
        for layer in ('raw','base','subject','refined'):
            (self.work/'media'/f'0123456789-002-{layer}.mov').touch()
        change = dict(self.clip,passes={'G':[.4,.25,.15,-.22,0]},subject={'tracker':'edge'},
                      refined={'tracker':'sam21'},useRefined=['G'],checking='G',control=[1,5,8])
        job = dict(run='0123456789',size=[3840,2160],whole=True,clips=[self.clip,change])
        (self.work/'job.json').write_text(json.dumps(job))
        with patch.object(timeline,'execute',return_value={'count':3}) as run:
            timeline.assemble(self.work,'G')
            code = run.call_args.args[0]
            self.assertIn('local total=90',code)
            self.assertIn('local width,height=3840,2160',code)
            self.assertIn(',2,"refined",',code)
            timeline.proofs(self.work,'G',motion=True)
            code = run.call_args.args[0]
            self.assertIn('{1,"motion-G-1-0.png"}',code)
            self.assertNotIn('motion-G-0-',code)

    def test_reject_unsafe_or_missing_pass_before_lua(self):
        for key,value in [('passes',{'F':[.2,True,.3,0,0]}),('profile',{'threshold':-.51}),
                          ('control',[0,0,99]),('control',[True]),('passes',{'F':[0,0,0,1.1,0]})]:
            self.clip[key]=value
            self.write()
            with patch.object(timeline,'execute') as run,self.assertRaises(ValueError):
                timeline.assemble(self.work,'F')
            run.assert_not_called()
            self.clip.pop(key)
        self.write()
        (self.work/'choices.json').write_text('{"choices":["H"]}')
        with patch.object(timeline,'execute') as run,self.assertRaises(ValueError):
            timeline.assemble(self.work,'D')
        run.assert_not_called()

    def test_release_needs_saved_idle_project_and_unchanged_process(self):
        status = dict(id='mine',saved=True,idle=True)
        with patch.object(transport,'state',return_value={'id':'mine'}), \
                patch.object(transport,'ready',return_value=True) as ready, \
                patch.object(transport.console,'_resolve_pid',return_value=57) as pid, \
                patch.object(timeline,'execute',return_value=status) as run:
            self.assertEqual(timeline.release(self.work),dict(pid=57))
            code = run.call_args.args[0]
            self.assertIn('p:GetCurrentTimeline():GetName()==name',code)
            self.assertIn('assert(pm:SaveProject()',code)
            self.assertIn('p:IsRenderingInProgress()',code)
            for bad in [dict(status,id='other'),dict(status,idle=False),dict(status,saved=False)]:
                run.return_value=bad
                with self.assertRaises(RuntimeError):
                    timeline.release(self.work)
            run.return_value=status
            pid.side_effect=[57,68]
            with self.assertRaises(RuntimeError):
                timeline.release(self.work)
            pid.side_effect=None
            ready.return_value=False
            run.reset_mock()
            with self.assertRaises(RuntimeError):
                timeline.release(self.work)
            run.assert_not_called()

    def test_render_is_not_resubmitted(self):
        with patch.object(timeline,'execute',return_value=dict(started=True,id='render-1')) as run:
            timeline.render(self.work,'D')
            with self.assertRaises(FileExistsError):
                timeline.render(self.work,'D')
            run.assert_called_once()

    def test_real_stdio_session_rejects_unknown_version_without_ui(self):
        command = [sys.executable,'-B','-I',LIB/'bridge.py']
        reply = subprocess.run(command,input='[{"tool":"assemble","args":{"version":"unknown"}}]',
                               capture_output=True,text=True,cwd=self.work,timeout=30)
        self.assertEqual(reply.returncode,1,reply.stderr)
        result = json.loads(reply.stdout)
        self.assertEqual((result['tool'],result['data']['failed']),('assemble','ValueError'))


if __name__ == '__main__':
    unittest.main()
