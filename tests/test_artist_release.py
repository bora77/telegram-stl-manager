import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from app.artist_release import ArtistRelease,latest_release
from app.subscription_store import SubscriptionStore
from app.telegram_cli import CLIError
from tests.test_support import configure_source,TEST_SOURCE
from tests.test_telegram_preview_images import message,TOPIC


class ArtistReleaseTests(unittest.TestCase):
    def test_latest_means_latest_post_not_highest_month(self):
        data={'id':TEST_SOURCE.chat_id,'messages':[message(201,'Artist 2026-12.zip'),message(202,'Artist 2025-01.zip')]}
        self.assertEqual(latest_release(data,TOPIC,TEST_SOURCE)['month'],'2025-01')
        data['messages'][-1]['raw']['ReplyTo']['ReplyToTopID']=999
        with self.assertRaises(CLIError):latest_release(data,TOPIC,TEST_SOURCE)

    def test_scoped_preview_is_cached_with_thumbnail_and_no_destination_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=configure_source(Path(temporary));store=SubscriptionStore(root)
            store.atomic_write(root/'data/creators.json',{'creators':[{'name':'Example','topic_url':TOPIC,'within_approved_group':True}]})
            service=ArtistRelease(store);source,creator,path=service.target(TOPIC)
            picture=io.BytesIO();Image.new('RGB',(800,600),'blue').save(picture,format='PNG');content=picture.getvalue()
            data={'id':TEST_SOURCE.chat_id,'messages':[message(201,album=9),message(202,'Example 2026-12.zip',album=9)]}
            class Client:
                source=TEST_SOURCE
                def __init__(self,**kwargs):pass
                def close(self):pass
                def _run(self,args,*other,**kwargs):
                    output=Path(args[args.index('--output')+1])
                    if args[1]=='files':output.write_text(json.dumps(data))
                    else:
                        output.write_bytes(content)
                        Path(args[args.index('--receipt')+1]).write_text(json.dumps({'message_id':201,'media_id':1201,'size':len(content),'sha256':hashlib.sha256(content).hexdigest()}))
            with patch('app.artist_release.TelegramCLI',Client):
                service.load(TOPIC,source,creator,path,{},(service.previews.directory/'worker.lock').open('a'))
            cached=service.status(TOPIC)
            self.assertEqual(cached['state'],'ready',cached);self.assertEqual(len(cached['images']),1)
            self.assertFalse(cached['stale']);self.assertEqual(service.start({'topic':TOPIC})['preview_job'],cached['preview_job'])
            data,mime=service.image(TOPIC,cached['images'][0]['id'])
            with Image.open(io.BytesIO(data)) as image:self.assertLessEqual(max(image.size),480)
            self.assertFalse((root/'downloads').exists())
            with self.assertRaises(ValueError):service.status(TOPIC+'1')
            with self.assertRaises(ValueError):service.image(TOPIC,'../secret')
