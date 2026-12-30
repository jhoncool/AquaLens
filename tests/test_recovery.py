"""Regression coverage for invalid MP4s, retained proofs and QuickTime AAC edits."""
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from resolve_agent import media, recording, recovery, review, studio


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root/'Resolve'
        self.folder.mkdir()
        self.job = dict(clips=[dict(frames=10,samples=[0,4,8],control=[1,3,5])],size=[160,90])
        self.verdict = dict(choices=['A'])

    def test_only_measured_lost_priming_is_restored_on_the_right_aac_track(self):
        expected = dict(tracks=[[0,26.333],[0,26.333],[0,26.108]])
        actual = dict(tracks=[[0,26.333],[0,26.333],[0,26.174]])
        edits = recording.audio_edits(expected,actual,[None,.066],[None,0])
        self.assertEqual(edits[0],'-bsf:a:1')
        self.assertEqual(edits[1],'setts=pts=PTS-round(0.066000000000/TB):dts=DTS-round(0.066000000000/TB)')
        for old,new in [(0,0),(None,.066),(.064,.02),(.066,None),(.266,.2+1.)]:
            self.assertEqual(recording.audio_edits(expected,actual,[None,old],[None,new]),[])
        actual['tracks'][-1][0] = .01
        self.assertEqual(recording.audio_edits(expected,actual,[None,.066],[None,0]),[])
        with self.assertRaises(ValueError):
            recording.audio_edits(expected,actual,[None],[None,.0])

    def test_secondary_codec_reuses_the_resolve_render_and_rechecks_both_modes(self):
        def edit(folder,version,target,codec):
            self.assertEqual(version,'D')
            target.write_text(codec)
        def whole(folder,job,source,trim,codec,target):
            target.write_text(codec)
            return 'copy-aligned'
        for src in (None,self.root/'original.mp4'):
            with patch.object(media,'encode',side_effect=edit),patch.object(recording,'encode',side_effect=whole), \
                    patch.object(review,'verify_export',side_effect=[ValueError('bad MP4'),{'samples':8}]) as check:
                path,stats = recovery.package(self.folder,self.job,['A'],self.root,'hevc',source=src,trim='trim')
                self.assertEqual(check.call_count,2)
                self.assertTrue(stats['codecFallback'])
                self.assertEqual(stats['codec'],'h264')
                self.assertEqual(stats['verification']['samples'],8)
                self.assertEqual(path.read_text(),'h264')
                self.assertFalse(check.call_args_list[0].args[-1].exists())
                if src:
                    self.assertEqual(stats['audioMode'],'copy-aligned')
                path.unlink()

    def test_incomplete_render_is_never_reported_as_a_movie(self):
        with patch.object(media,'encode',side_effect=sp.CalledProcessError(1,['ffmpeg'])) as failed, \
                patch.object(review,'verify_export') as verify,self.assertRaises(sp.CalledProcessError):
            recovery.package(self.folder,self.job,['A'],self.root,'h264')
        self.assertEqual(failed.call_count,2)
        verify.assert_not_called()
        self.assertFalse((self.root/'result.json').exists())
        self.assertIsNone(recovery.preserve(self.folder,'verify',self.job,self.verdict))
        self.assertIsNone(recovery.preserve(self.folder,'connect',None,None))

    def test_no_preview_can_replace_a_file_or_follow_a_link(self):
        target = self.root/recovery.PREVIEW
        other = self.root/'previous.mp4'
        other.write_bytes(b'previous')
        target.symlink_to(other)
        def create(folder,job,choices,destination):
            destination.write_bytes(b'current')
        with patch.object(recovery,'_full',side_effect=create):
            self.assertIsNone(recovery.preserve(self.folder,'verify',self.job,self.verdict))
            self.assertEqual(other.read_bytes(),b'previous')
            target.unlink()
            self.assertEqual(recovery.preserve(self.folder,'verify',self.job,self.verdict),'render')
            self.assertEqual(target.read_bytes(),b'current')

    def test_corrupted_render_reverts_to_proofs_including_mid_comparison_failure(self):
        def samples(folder,job,choices,work,target):
            self.assertEqual(choices,['A'])
            target.write_bytes(b'proofs')
            return 'samples'
        with patch.object(recovery,'_full',side_effect=ValueError), \
             patch.object(recovery,'_samples',side_effect=samples):
            self.assertEqual(recovery.preserve(self.folder,'verify',self.job,self.verdict),'samples')
            (self.root/recovery.PREVIEW).unlink()
            (self.folder/'choices.json').write_text('{"shots":[{"order":["F","A"]}]}')
            self.assertEqual(recovery.preserve(self.folder,'proof',self.job,None),'samples')
        studio.paused(self.root,'verify',ValueError('Изменилась синхронизация звука'),'samples')
        status = json.loads((self.root/'paused.json').read_text())
        self.assertIn('синхронизация звука',status['message'])
        self.assertIn('без звука',status['message'])
        self.assertEqual(status['bestPreview'],'samples')
        self.assertFalse((self.root/'result.json').exists())


if __name__=='__main__':
    unittest.main()
