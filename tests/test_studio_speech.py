"""Paid boundaries are simulated. Exercise actual disk, queue, plans, validation and review."""
import json
import threading
from unittest.mock import patch

from test_studio_desk import DeskFixture, core, credentials, online, providers, service, tracks
from video_learning.desk import reconcile, review, timing


class Speech(DeskFixture):
    def setUp(self):
        super().setUp()
        self.vault_fixture()
        self.client = self.app.online
        self.vault = self.client.vault

    def send(self, choices, **kwargs):
        plan = self.client.plan(self.dir, choices=choices)
        self.app.send(self.uid, plan["ticket"], **kwargs)
        self.app.tasks.queue.join()
        return self.app.tasks.list()[0]

    def combined(self):
        d = self.account("doubao", name="首选")
        b = self.account("bailian", name="备选")
        barrier = threading.Barrier(2, timeout=6)
        counts = {"doubao":0, "bailian":0}
        def service_call(data, config):
            pid = config["provider"]
            barrier.wait()
            counts[pid] += 1
            if counts[pid] == 2:
                return "结尾"
            return "这期是第2期" if pid == "doubao" else "这期是第3期"
        with patch.object(online, "transcribe", side_effect=service_call):
            result = self.send([d,b])
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(sorted(r["percent"] for r in result["lanes"]), [100,100])
        self.assertEqual(counts, {"doubao":2, "bailian":2})
        return self.app.detail(self.uid)

    def test_vault_reload_preference_same_model_rotation_duplicate_and_deletion(self):
        a = self.account()
        d = self.account("doubao")
        d2 = self.account("doubao", "different-not-real-value", name="另一个")
        self.assertNotIn("secret", d)
        self.assertEqual(self.app.settings()["cloud"]["default"],d["id"])
        self.client.change(a["id"], a["revision"], "default")
        fresh = service.Workspace(self.library, self.root/"设置", inherit=False, background=False)
        self.assertEqual(fresh.settings()["cloud"]["default"], a["id"])
        self.assertEqual(self.client.plan(self.dir)["requests"],2)
        self.assertEqual(self.client.plan(self.dir, choices=[d,d2])["requests"],4)
        for args in (dict(name="新名称"), dict(name="另一个", secret="a-new-secret-for-tests")):
            with self.assertRaises(core.Problem):
                self.account("doubao", **args)
        with self.assertRaises(core.Problem):
            self.client.plan(self.dir, choices=[d,d])
        with self.assertRaises(core.Problem):
            self.app.rpc("key", {"secret":"new-one-only-for-tests"})
        updated = self.account("doubao", "new-secret-for-testing", name=d["name"], uid=d["id"], revision=d["revision"])
        with self.assertRaises(core.Problem):
            self.client.change(d["id"], d["revision"], "remove")
        self.assertEqual(self.vault.resolve(updated)["secret"],"new-secret-for-testing")
        self.client.change(updated["id"],updated["revision"],"remove")
        self.assertEqual(len(fresh.settings()["cloud"]["profiles"]), 2)
        self.assertNotIn("new-secret-for-testing", json.dumps(fresh.settings()))

    def test_address_edit_never_reuses_secret_and_plaintext_never_fallback(self):
        a = self.account()
        with self.assertRaises(core.Problem):
            self.account("compatible", "", "另一路", model="whisper", endpoint="https://example.org/asr",
                         uid=a["id"], revision=a["revision"])
        for bad in ["http://foo.net/v1", "https://api.openai.com@bad.com/asr", "https://bad.org/v1?token=p",
                    "https://127.0.0.1/foo", "https://foo.net:70000/v1", "https://foo.net/v1/../x"]:
            with self.assertRaises(core.Problem):
                providers.validate("compatible", bad, "whisper")
        with self.assertRaises(core.Problem):
            self.account("bailian",endpoint="https://dashscope.aliyuncs.com.fake.org/compatible-mode/v1/chat/completions")
        with self.assertRaises(core.Problem):
            self.account("doubao", name="dummy-test-key")
        before = self.vault.file.read_bytes()
        with patch.object(credentials, "protect", side_effect=core.Problem("no keyring")):
            self.assertTrue(self.client.settings()["error"])
            with self.assertRaises(core.Problem):
                self.account("doubao")
            self.assertEqual(before, self.vault.file.read_bytes())
        with patch.object(providers.http.client,"HTTPSConnection") as remote:
            reply = self.vault.test(a["id"],a["revision"])
            self.assertIn("未发送",reply["message"])
            remote.return_value.request.assert_not_called()

    def test_provider_request_contract_and_no_redirect_or_echo(self):
        for provider in ("openai","doubao","bailian","compatible"):
            extras = dict(endpoint="https://custom.example.net/v1/audio/transcriptions", model="foo") if provider=="compatible" else {}
            c = self.vault.resolve(self.account(provider, **extras))
            with patch.object(providers.http.client, "HTTPSConnection") as transport:
                res = transport.return_value.getresponse.return_value
                res.status = 200
                res.getheader.return_value = "20000000"
                res.read.return_value = json.dumps(dict(text="你好",result={"text":"你好"},
                    choices=[{"message":{"content":"你好"},"finish_reason":"stop"}])).encode()
                self.assertEqual(providers.transcribe(b"RIFF",c), "你好")
                args = transport.return_value.request.call_args
                headers, body = args.kwargs["headers"], args.kwargs["body"]
                self.assertNotIn(c["secret"].encode(), body)
                self.assertEqual("X-Api-Key" in headers, provider=="doubao")
                self.assertEqual("Authorization" in headers, provider!="doubao")
                if provider=="bailian":
                    self.assertIn(b"data:audio/wav;base64,",body)
                elif provider=="doubao":
                    self.assertEqual(json.loads(body)["audio"]["data"], "UklGRg==")
                else:
                    self.assertIn(b"RIFF",body)
                res.status = 307
                with self.assertRaises(core.Problem):
                    providers.transcribe(b"test", c)
                self.assertEqual(transport.return_value.request.call_count, 2)

    def test_receipt_isolation_stale_grant_and_no_hidden_replay(self):
        a,b = self.account(),self.account("bailian")
        p,q = (self.client.plan(self.dir,choices=[a]) for _ in range(2))
        with patch.object(online,"transcribe", side_effect=TimeoutError("secret")) as sent:
            with self.assertRaisesRegex(core.Problem, "未重发"):
                self.client.execute(self.dir,None,p["ticket"],lambda x:None)
            with self.assertRaisesRegex(core.Problem, "回执已变更"):
                self.client.execute(self.dir,None,q["ticket"],lambda x:None,True)
            self.assertEqual(sent.call_count,1)
        with patch.object(online, "transcribe", return_value="文本") as remote:
            result = self.send([b,a])
            self.assertEqual(result["state"],"failed")
            remote.assert_not_called()
            self.assertEqual(self.send([b])["state"],"done")
            self.assertEqual(self.send([a,b],acknowledge=True)["state"],"done")
            self.assertEqual(remote.call_count,4)
            self.assertEqual(self.send([a,b])["state"],"done")
            self.assertEqual(remote.call_count,4)
        logfile = self.app.tasks.file.parent/"service-times.jsonl"
        events = [json.loads(s) for s in logfile.read_text(encoding="utf8").splitlines()]
        self.assertEqual(events[-1]["reused"],2)
        for private in ("dummy-test-key","文本","https://"):
            self.assertNotIn(private,logfile.read_text(encoding="utf8"))

    def test_all_rows_including_matches_and_confirmed_choices_survive(self):
        d = self.combined()
        self.assertEqual(len(d["versions"]),1)
        self.assertEqual(d["audit"]["different"],[1])
        tid = d["track"]
        packet = self.app.review.worksheet(self.uid,tid)
        self.assertEqual(len(packet["rows"]),2)
        self.assertNotIn("dummy-test-key",str(packet))
        rows = [dict(line=x["line"],text=x["current"],reason="对照上下文",uncertain=False) for x in packet["rows"]]
        for invalid in [rows[:1], rows[::-1], rows+rows, [rows[0],rows[0]]]:
            with self.assertRaises(core.Problem):
                self.app.review.receive(self.uid,tid,json.dumps(dict(id=tid,rows=invalid)))
        candidate = self.app.review.receive(self.uid,tid,json.dumps(dict(id=tid,rows=rows)))
        self.assertTrue(candidate["rows"][0]["uncertain"])
        self.assertEqual(self.app.detail(self.uid)["track"],tid)
        with self.assertRaises(core.Problem):
            self.app.review.apply(self.uid,tid,d["rev"],"stale")
        reply = self.app.review.apply(self.uid,tid,d["rev"],candidate["hash"])
        self.assertEqual(reply["remaining"],1)
        current = self.app.detail(self.uid)
        self.assertEqual(current["audit"]["reviewed"],[2])
        self.app.catalog.correct(self.uid,current["track"],current["rev"],1,
            current["rows"][0]["text"],"这期是第3期","","已回听原音",confirm=True)
        finished = self.app.detail(self.uid)
        self.assertTrue(finished["audit"]["complete"])
        exported = service.export(self.library,self.uid,finished["track"],"md")
        self.assertIn("全文订正稿",exported)
        self.assertNotIn("第2期",exported)
        self.assertEqual(len([v for v in finished["versions"] if v["latest_in_branch"]]),1)
        with self.assertRaises(core.Problem):
            self.app.review.receive(self.uid,tid,json.dumps(dict(id=tid,rows=rows)))

    def test_same_text_confirm_and_paid_review_is_explicit(self):
        d = self.combined()
        c = self.account("review",name="审校模型",endpoint="https://example.net/v1/chat/completions",model="test")
        with self.assertRaises(core.Problem):
            self.client.plan(self.dir,choices=[c])
        tid = d["track"]
        first = d["rows"][0]["text"]
        self.app.catalog.correct(self.uid,tid,d["rev"],1,first,first,"","回听无误",confirm=True)
        d = self.app.detail(self.uid)
        tid = d["track"]
        def answer(config,instruction,data):
            self.assertTrue(data["rows"][0]["locked"])
            self.assertNotIn("dummy-test-key",str(data))
            return dict(id=data["id"],rows=[dict(line=x["line"],text=x["current"],reason="据原文",uncertain=False)
                                           for x in data["rows"]])
        with patch.object(providers,"review",side_effect=answer) as remote:
            spec = self.app.review.plan(self.uid,tid,c)
            remote.assert_not_called()
            self.app.review.send(self.uid,tid,spec["ticket"])
            self.app.tasks.queue.join()
            with self.assertRaises(core.Problem):
                self.app.review.send(self.uid,tid,spec["ticket"])
            self.assertEqual(self.app.review.plan(self.uid,tid,c)["requests"],0)
            self.assertEqual(remote.call_count,1)
        d = self.app.detail(self.uid)
        self.assertEqual(d["track"],tid)
        self.app.review.apply(self.uid,tid,d["rev"],d["audit"]["proposal"]["hash"])
        self.assertTrue(self.app.detail(self.uid)["audit"]["complete"])

    def test_mixed_local_profiles_and_nonduplicated_vote(self):
        c = self.account("doubao")
        with patch.object(core, "tool", return_value=str(self.source)), \
             patch.object(self.app.components,"models",return_value={"small":str(self.source)}), \
             patch.object(tracks, "transcribe",return_value=["本地","结尾"]) as local, \
             patch.object(online, "transcribe",side_effect=["首选","结尾"]) as cloud:
            options = self.client.settings()["options"]
            self.assertEqual(options[0],c)
            self.client.change("local-small","small","default")
            self.assertEqual(self.client.plan(self.dir)["requests"],0)
            result = self.send(options)
            self.assertEqual(result["state"],"done",result)
            self.assertEqual(len(local.call_args.kwargs["slices"]),2)
            self.assertEqual(cloud.call_count,2)
            self.assertEqual(self.app.detail(self.uid)["rows"][0]["text"],"首选")
        self.assertEqual(reconcile._choose(["主","副","副"],["a","b","b"]),"主")
        self.assertEqual(reconcile._choose(["主","副","副"],["a","b","c"]),"副")

    def test_prediction_is_bounded_and_does_not_complete_in_flight(self):
        row = dict(state="running", startTime=1, pieceTime=5, covered=25, next=50, length=100, estimate=20)
        self.assertLess(timing.display(row,100)["percent"],50)
        self.assertTrue(timing.display(row,100)["predicted"])
        row.update(state="done", covered=100)
        self.assertEqual(timing.display(row,100)["percent"],100)

    def test_first_added_order_does_not_depend_on_random_config_ids(self):
        with patch.object(credentials, "token_hex", side_effect=["z","q","a","r"]):
            first = self.account("doubao",name="个人")
            self.account("doubao", "another-key-for-test",name="工作")
        self.assertEqual(self.client.settings()["default"], first["id"])
        self.assertEqual(self.client.settings()["options"][0]["name"],"个人")

    def test_local_only_uses_native_output_and_no_network(self):
        with patch.object(core,"tool",return_value=str(self.source)), \
             patch.object(self.app.components,"models",return_value={"small":str(self.source)}), \
             patch.object(tracks,"transcribe",return_value={"track":self.track(),"engine":"local"}) as local, \
             patch.object(online,"transcribe",side_effect=AssertionError) as remote:
            spec = self.client.plan(self.dir)
            self.assertTrue(spec["native"])
            self.client.execute(self.dir,None,spec["ticket"],lambda *args:None)
            self.assertNotIn("slices", local.call_args.kwargs)
            remote.assert_not_called()

    def test_reconcile_never_loses_empty_parts_or_clipped_final_timestamp(self):
        rows = [dict(name=n,model=n) for n in ("a","b")]
        result = reconcile.draft(self.dir,[[0,20],[20,46.008]],rows,[["","甲"],["","乙"]],None)
        base = tracks.load(self.dir,result["track"])[1]
        self.assertEqual(base["rows"][-1]["end"],46)
        self.assertEqual(reconcile.inspect(self.dir,base)["different"],[1,2])
        self.assertEqual(online.intervals(8,[dict(start=0,end=4,speaker_id="a"),
                                            dict(start=4,end=8,speaker_id="b")]),[[0,4],[4,8]])

    def test_no_network_if_one_receipt_directory_cannot_be_created(self):
        choices = [self.account("doubao"), self.account("bailian")]
        plan = self.client.plan(self.dir, choices=choices)
        conflict = self.dir/"remote-asr"/plan["lanes"][1]["job"]
        conflict.parent.mkdir(exist_ok=True)
        conflict.write_bytes(b"occupied")
        with patch.object(online, "transcribe") as mock:
            self.app.send(self.uid,plan["ticket"])
            self.app.tasks.queue.join()
            self.assertEqual(self.app.tasks.list()[0]["state"],"failed")
            self.assertEqual(mock.call_count,0)
        self.assertEqual(conflict.read_bytes(),b"occupied")

    def test_paid_text_batches_and_unknown_receipt(self):
        a = self.combined()
        key = self.account("review",endpoint="https://example.net/v1/chat/completions",model="test")
        p = self.app.review.plan(self.uid,a["track"],key)
        with patch.object(providers, "review",return_value={"rows":[]}) as mock:
            self.app.review.send(self.uid,a["track"],p["ticket"])
            self.app.tasks.queue.join()
            self.assertEqual(self.app.tasks.list()[0]["state"],"failed")
            failed = self.app.review.plan(self.uid,a["track"],key)
            self.assertTrue(failed["pending"])
            with self.assertRaises(core.Problem):
                self.app.review.send(self.uid,a["track"],failed["ticket"])
            self.assertEqual(mock.call_count,1)
            self.assertIsNone(self.app.detail(self.uid)["audit"]["proposal"])
        groups=list(review.batches(dict(id=a["track"],rows=[{"line":k} for k in range(1,32)])))
        self.assertEqual([len(g["rows"]) for g in groups],[12,12,7])
        self.assertEqual([r["line"] for g in groups for r in g["rows"]],list(range(1,32)))

    def test_proxy_connect_has_no_auth_and_connection_failure_never_sends(self):
        config = self.vault.resolve(self.account())
        with patch.object(providers,"getproxies",return_value={"https":"http://proxy.example.net:8080"}), \
             patch.object(providers,"proxy_bypass",return_value=False), \
             patch.object(providers.http.client,"HTTPSConnection") as transport:
            client = transport.return_value
            client.connect.side_effect=TimeoutError()
            with self.assertRaisesRegex(providers.Declined,"未发送"):
                providers.transcribe(b"audio",config)
            client.set_tunnel.assert_called_once_with("api.openai.com",443)
            client.request.assert_not_called()
            self.assertNotIn("dummy-test-key",str(transport.mock_calls))

    def test_resume_partial_success_and_charge_uncertainty(self):
        healthy=self.account("doubao")
        slow=self.account("bailian")
        calls=[]
        def timed(data,config):
            calls.append(config["provider"])
            if config["provider"]=="bailian":
                raise TimeoutError("test")
            return "片段"
        with patch.object(online,"transcribe",side_effect=timed):
            failure=self.send([healthy,slow])
        self.assertEqual(failure["state"],"failed")
        self.assertEqual([r["state"] for r in failure["lanes"]],["done","failed"])
        self.assertEqual(failure["lanes"][1]["code"],"timeout")
        self.assertTrue(failure["lanes"][1]["billingUnknown"])
        self.assertEqual(calls.count("doubao"),2)
        self.assertEqual(calls.count("bailian"),1)
        preview=self.app.recovery(failure["id"])
        self.assertEqual([c["requestParts"] for c in preview["lanes"]],[[],[1,2]])
        self.assertEqual(preview["lanes"][1]["pendingParts"],[1])
        with patch.object(online,"transcribe",return_value="成功") as remote:
            self.app.send(self.uid,preview["ticket"],parentTask=failure["id"])
            self.app.tasks.queue.join()
            self.assertEqual(self.app.tasks.list()[0]["state"],"failed")
            remote.assert_not_called()
            safe=self.app.recovery(failure["id"])
            self.app.send(self.uid,safe["ticket"],parentTask=failure["id"],acknowledge=True)
            self.app.tasks.queue.join()
            done=self.app.tasks.list()[0]
            self.assertEqual(done["state"],"done",done)
            self.assertEqual(done["parentTask"],failure["id"])
            self.assertEqual(done["attemptKind"],"resume")
            self.assertEqual(remote.call_count,2)
            self.assertEqual([c["calls"] for c in done["lanes"]],[0,2])
            self.assertEqual(done["lanes"][0]["reused"],2)

    def test_combine_only_and_invalid_receipt_block(self):
        choices=[self.account("doubao"),self.account("bailian")]
        with patch.object(online,"transcribe",return_value="正常"),patch.object(
                reconcile,"draft",side_effect=core.Problem("测试合成失败")):
            failed=self.send(choices)
        self.assertEqual(failed["state"],"failed")
        self.assertEqual([r["state"] for r in failed["lanes"]],["done","done"])
        plan=self.app.recovery(failed["id"])
        self.assertEqual(plan["requests"],0)
        with patch.object(online,"transcribe") as remote:
            self.app.send(self.uid,plan["ticket"],parentTask=failed["id"])
            self.app.tasks.queue.join()
            self.assertEqual(self.app.tasks.list()[0]["state"],"done")
            remote.assert_not_called()
            other=self.app.recovery(failed["id"])
            path=self.dir/"remote-asr"/plan["lanes"][1]["job"]/"1.json"
            core.save(path,dict(core.read(path),text="篡改"))
            with self.assertRaisesRegex(core.Problem,"回执损坏"):
                self.client.execute(self.dir,None,other["ticket"],lambda *_:None,True)
            remote.assert_not_called()

    def test_local_plus_two_providers_resume_only_unconfirmed_fragments(self):
        self.enterContext(patch.object(core,"tool",return_value=str(self.source)))
        self.enterContext(patch.object(tracks,"tool",return_value=str(self.source)))
        self.enterContext(patch.object(self.app.components,"models",return_value={"small":str(self.source)}))
        options=[dict(id="local-small",revision="small"),self.account("doubao"),self.account("bailian")]
        barrier=threading.Barrier(3,timeout=8)
        hits={"local":0,"doubao":0,"bailian":0}
        def invoke(key):
            hits[key]+=1
            if hits[key]==1:
                barrier.wait()
        def cloud(data,cfg):
            provider=cfg["provider"]
            invoke(provider)
            if provider=="bailian":
                raise TimeoutError("fixture")
            return "已返回"
        def local(args,*,cwd,**kwargs):
            invoke("local")
            core.save(cwd/(args[args.index("-of")+1]+".srt"),b"1\n00:00.000 --> 00:02.000\nword\n")
        with patch.object(online,"transcribe",side_effect=cloud),patch.object(tracks,"run",side_effect=local):
            failed=self.send(options)
        self.assertEqual(failed["state"],"failed",failed)
        self.assertEqual(hits,{"local":2,"doubao":2,"bailian":1})
        self.assertFalse(self.app.detail(self.uid)["track"])
        self.assertEqual([r["state"] for r in failed["lanes"]],["done","done","failed"])
        self.assertTrue(all(r["elapsed"]>=0 for r in failed["lanes"]))
        plan=self.app.recovery(failed["id"])
        self.assertEqual([c["done"] for c in plan["lanes"]],[2,2,0])
        self.assertEqual((plan["requests"],plan["lanes"][2]["pendingParts"]),(2,[1]))
        with patch.object(tracks,"run",side_effect=AssertionError) as rerun,patch.object(
                online,"transcribe",return_value="已返回") as remote:
            self.app.send(self.uid,plan["ticket"],acknowledge=True,parentTask=failed["id"])
            self.app.tasks.queue.join()
            completed=self.app.tasks.list()[0]
            self.assertEqual(completed["state"],"done",completed)
            self.assertEqual([r["calls"] for r in completed["lanes"]],[0,0,2])
            self.assertEqual([r["reused"] for r in completed["lanes"]],[2,2,0])
            rerun.assert_not_called()
            self.assertEqual([c.args[1]["provider"] for c in remote.call_args_list],["bailian","bailian"])

    def test_missing_or_ambiguous_billing_marker_never_sends_without_review(self):
        cfg=self.account("doubao")
        plan=self.client.plan(self.dir,choices=[cfg])
        marker=self.dir/"remote-asr"/plan["lanes"][0]["job"]/"0.pending"
        with patch.object(online,"transcribe") as remote:
            with patch.object(online,"save",side_effect=PermissionError("read only")):
                failed=self.send([cfg])
                self.assertEqual(failed["state"],"failed")
                self.assertEqual(failed["lanes"][0]["calls"],0)
            core.save(marker,b"corrupt")
            with self.assertRaisesRegex(core.Problem,"计费标记"):
                self.client.plan(self.dir,choices=[cfg])
            core.save(marker,dict(declined=True,request="unknown"))
            self.assertTrue(self.client.plan(self.dir,choices=[cfg])["pending"])
            with self.assertRaisesRegex(core.Problem,"已变更"):
                self.client.execute(self.dir,None,plan["ticket"],lambda *_:None,True)
            remote.assert_not_called()

    def test_recovery_never_switches_a_service_or_sends_on_an_expired_ticket(self):
        choices=[self.account("doubao"),self.account("bailian")]
        with patch.object(online,"transcribe",side_effect=TimeoutError):
            failure=self.send(choices)
        with patch.object(online,"transcribe") as remote:
            plan=self.app.recovery(failure["id"])
            with patch.object(online.time,"monotonic",return_value=10**15):
                with self.assertRaisesRegex(core.Problem,"过期"):
                    self.client.execute(self.dir,None,plan["ticket"],lambda *_:None,True)
            self.client.change(choices[0]["id"],choices[0]["revision"],"remove")
            with self.assertRaisesRegex(core.Problem,"原服务"):
                self.app.recovery(failure["id"])
            remote.assert_not_called()
