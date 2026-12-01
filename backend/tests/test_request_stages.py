import asyncio

from src.core.usage_tracking import new_stages, request_stages, stage
from src.documents.research_metrics import ObservedResearch, corpus_version


def test_nested_and_concurrent_parts_of_one_step_count_once():
    @stage('retrieval', 'vector')
    async def part():
        await asyncio.sleep(.1)

    async def run():
        stages = new_stages()
        request_stages.set(stages)
        async with stage('retrieval'):
            await asyncio.gather(part(), asyncio.wait_for(part(), 5))
        return stages
    stages = asyncio.run(run())
    assert .09 < stages['seconds']['retrieval'] < .18
    assert stages['counts'] == {'vector': 2}


def test_observed_request_records_its_own_steps():
    class Engine:
        async def answer(self, question):
            async with stage('retrieval', 'graph'):
                await asyncio.sleep(0)
            return {'b1_decision': 'SEARCH'}

    class Metrics:
        def record(self, *args, **kwargs):
            self.stages = kwargs['stages']
    metrics = Metrics()
    asyncio.run(ObservedResearch(Engine(), metrics).answer('q'))
    assert 'retrieval' in metrics.stages['seconds'] and metrics.stages['counts'] == {'graph': 1}


def test_outside_a_chat_request_nothing_is_measured():
    @stage('retrieval')
    async def part():
        return 5
    assert asyncio.run(part()) == 5


def test_corpus_version_is_found_inside_a_bundle():
    assert corpus_version({'corpus_version_id': 'c1'}) == 'c1'
    assert corpus_version({'evidence_packs': [{'schema_version': '1.2'}, {'corpus_version_id': 'c2'}]}) == 'c2'
    assert corpus_version({'evidence_packs': [{'schema_version': '1.2'}]}) is None
    assert corpus_version({}) is None
