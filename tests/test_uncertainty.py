from dataclasses import replace, fields
from fractions import Fraction as F
from itertools import product
from pathlib import Path
import tempfile
import unittest

from chronos_nexus.datasets import DatasetConfig, generate
from chronos_nexus.models import Mission, Rate, TravelOutcome
from chronos_nexus.schedule_validation import validate_schedule
from chronos_nexus.scheduling import GreedyScheduler, SchedulingLimits
from chronos_nexus.simulation import Simulator
from chronos_nexus.uncertainty import (OutcomeStreams, UncertaintyPolicy, travel_distribution,
    edge_distribution, job_probability, adjusted_evaluation)
from chronos_nexus.validation import ValidationError
from tests.test_scheduling import tiny, observation, planner
from tests import test_scheduling as scheduling_fixtures
from tests.test_simulation import idle


VARIABLE = (TravelOutcome(Rate(1,2),Rate(1,2)),TravelOutcome(Rate(3,2),Rate(1,2)))


def alternatives():
    s = tiny(8,(Mission("m","a","c","food",2,8,1,1),))
    ab,ba,ac,ca = s.routes
    routes = (replace(ac,travel_time=1,reliability=.45),replace(ab,reliability=.99),
              replace(ab,id="bc",origin="b",destination="c",reliability=.99),ca,ba)
    return replace(s,routes=routes,route_count=len(routes))


def aware(s, **kwargs):
    return GreedyScheduler(allocation=False,limits=SchedulingLimits(local_trials=0),
        uncertainty_policy=UncertaintyPolicy(**kwargs))(observation(s))


class UncertaintyTests(unittest.TestCase):
    def test_exact_rounding_and_fleet_maximum(self):
        d = ((F(1,2),F(1,2)),(F(3,2),F(1,2)))
        self.assertEqual(travel_distribution(3,d,F(2)),((1,F(1,2)),(3,F(1,2))))
        self.assertEqual(travel_distribution(3,d,F(2),2),((1,F(1,4)),(3,F(3,4))))
        self.assertEqual(travel_distribution(1,d,F(2)),((1,F(1)),))

    def test_professor_route_example_has_exact_ten_hour_mean(self):
        # One explicit approved-model completion of the professor's range/mean;
        # the brief does not specify the probability mass within that range.
        d=((F(4,5),F(5,7)),(F(3,2),F(2,7)))
        law=travel_distribution(600,d,F(1))
        self.assertEqual(law,((480,F(5,7)),(900,F(2,7))))
        self.assertEqual(sum(t*p for t,p in law),600)
        s=tiny(1000)
        e=replace(s.routes[0],travel_time=600,reliability=.96,risk=.12,
            travel_distribution=(TravelOutcome(Rate(4,5),Rate(5,7)),TravelOutcome(Rate(3,2),Rate(2,7))))
        s=replace(s,routes=(e,),route_count=1)
        o=observation(s); job=planner()(o).plan.jobs[0]
        self.assertEqual(job_probability(o,job).survival,F(24,25))

    def test_reproducible_separate_domains_and_unrelated_traversals(self):
        s=tiny(); e=replace(s.routes[0],travel_time=2,reliability=.7,travel_distribution=VARIABLE)
        ship=replace(s.spacecraft[0],reliability=.6)
        for seed in range(30):
            a,b=OutcomeStreams(seed),OutcomeStreams(seed)
            expected=[a.traversal(e,ship) for _ in range(3)]
            b.traversal(replace(e,id="unrelated"),ship)
            b.traversal(e,replace(ship,id="other"))
            self.assertEqual(expected,[b.traversal(e,ship) for _ in range(3)])
            c=OutcomeStreams(seed)
            plain=[c.traversal(replace(e,travel_distribution=()),ship) for _ in range(3)]
            self.assertEqual([x[1:] for x in expected],[x[1:] for x in plain])

    def test_independent_probability_calibration_and_boundaries(self):
        s=tiny(); e=replace(s.routes[0],travel_time=2,reliability=.7,travel_distribution=VARIABLE)
        ship=replace(s.spacecraft[0],reliability=.6)
        survivors=fast=both=0
        for seed in range(1500):
            out=OutcomeStreams(seed)
            duration,alive,_=out.traversal(e,ship)
            survivors+=alive; fast+=duration==1; both+=alive and duration==1
            self.assertEqual(out.statistics["route_trials"],1)
            self.assertEqual(out.statistics["spacecraft_trials"],1)
        self.assertAlmostEqual(survivors/1500,.42,delta=.04)
        self.assertAlmostEqual(fast/1500,.5,delta=.04)
        self.assertAlmostEqual(both/1500,.21,delta=.04)
        self.assertEqual(OutcomeStreams(0).traversal(replace(e,reliability=0),ship)[2],"route transit failure")
        self.assertEqual(OutcomeStreams(0).traversal(replace(e,reliability=1),replace(ship,reliability=0))[2],"spacecraft transit failure")

    def test_exact_job_distribution_matches_enumerated_outcomes(self):
        s=tiny(12,(Mission("one","a","b","food",1,12,2,1),Mission("two","a","b","food",1,12,1,1)))
        s=replace(s,routes=tuple(replace(e,travel_time=2,travel_distribution=VARIABLE,reliability=.9) for e in s.routes),
                  spacecraft=(replace(s.spacecraft[0],reliability=.8),))
        o=observation(s); jobs=planner()(o).plan.jobs
        self.assertEqual(len(jobs),2)
        report=job_probability(o,jobs[-1],jobs)
        steps=[step for j in jobs for step in j.steps]
        laws=[edge_distribution(next(e for e in s.routes if e.id==st.route_id),1) if st.kind=="travel"
              else ((st.end-st.start,F(1)),) for st in steps]
        expected={}
        for outcomes in product(*laws):
            time,prob=0,F(1)
            for st,(duration,p) in zip(steps,outcomes): time=max(time,st.start)+duration; prob*=p
            expected[time]=expected.get(time,F(0))+prob
        self.assertEqual(dict(report.completion),expected)
        self.assertEqual(report.survival,F(72,100)**3)
        self.assertEqual(report.on_time_given_survival,sum(p for t,p in expected.items() if t<=12))
        self.assertTrue(report.exact)

    def test_state_coarsening_is_pessimistic_and_preserves_mass(self):
        s=tiny(10,(Mission("m","a","c","food",1,7,1,1),))
        s=replace(s,routes=tuple(replace(e,travel_distribution=VARIABLE) for e in s.routes))
        o=observation(s); job=planner()(o).plan.jobs[0]
        full=job_probability(o,job); bounded=job_probability(o,job,policy=UncertaintyPolicy(states=1))
        self.assertFalse(bounded.exact)
        self.assertEqual(sum(p for _,p in bounded.completion),1)
        self.assertLessEqual(bounded.success,full.success)
        self.assertLessEqual(len(bounded.completion),1)

    def test_unknown_active_parent_is_not_an_exact_arrival_forecast(self):
        o=observation(tiny()); j=planner()(o).plan.jobs[0]
        o=replace(o,active_job_ids=frozenset({"active"}))
        report=job_probability(o,replace(j,predecessors=("active",)))
        self.assertEqual(report.success,0)
        self.assertFalse(report.exact)

    def test_reliability_chooses_safer_route(self):
        s=alternatives()
        nominal=planner()(observation(s)); cautious=aware(s)
        self.assertEqual([st.route_id for st in nominal.plan.jobs[0].steps if st.kind=="travel"],["ac"])
        self.assertEqual([st.route_id for st in cautious.plan.jobs[0].steps if st.kind=="travel"],["ab","bc"])
        validate_schedule(observation(s),cautious)
        self.assertGreater(adjusted_evaluation(observation(s),cautious).score,adjusted_evaluation(observation(s),nominal).score)

    def test_reliability_selects_reliable_spacecraft(self):
        s=tiny(); ship=s.spacecraft[0]
        s=replace(s,spacecraft=(replace(ship,id="a",reliability=.2),replace(ship,id="z",reliability=.99)))
        self.assertEqual(aware(s).plan.jobs[0].spacecraft_ids,("z",))

    def test_variance_changes_route_and_chance_filter_preserves_feasibility(self):
        s=tiny(); e=s.routes[0]
        s=replace(s,routes=(replace(e,travel_time=2,travel_distribution=VARIABLE),
                            replace(e,id="safe",travel_time=3)),route_count=2)
        p=aware(s,delay_weight=2)
        self.assertEqual(p.plan.jobs[0].steps[-1].route_id,"safe")
        s=replace(s,routes=s.routes[:1],route_count=1,missions=(replace(s.missions[0],deadline=3),))
        self.assertFalse(aware(s,min_on_time=.75).plan.jobs)
        self.assertTrue(aware(s,min_on_time=.5).plan.jobs)

    def test_failed_first_traversal_releases_downstream_holds_and_conserves(self):
        s=tiny(8,(Mission("one","a","b","food",2,8,2,1),Mission("two","a","b","food",2,8,1,1)))
        s=replace(s,routes=tuple(replace(e,reliability=.000001) for e in s.routes))
        sim=Simulator(s,outcome_seed=0); result=sim.run(planner())
        self.assertEqual(sim.ledger.rows["lost"]["food"],2)
        self.assertEqual(result.statistics["completed_missions"].value,0)
        self.assertFalse(sim.scheduling.pending)
        self.assertFalse(sim.reservations.entries)
        self.assertFalse(sim.rejected_plans)
        sim.assert_conservation(); sim.repair.index.assert_consistent()

    def test_observation_excludes_seeds_and_future_draws(self):
        s=replace(tiny(),routes=tuple(replace(e,travel_distribution=VARIABLE) for e in tiny().routes))
        a,b=Simulator(s,outcome_seed=11),Simulator(s,outcome_seed=70)
        self.assertEqual(a.observation(),b.observation())
        self.assertFalse(any("seed" in f.name or "rng" in f.name for f in fields(a.observation())))

    def test_fleet_independent_samples_and_surviving_original_cargo(self):
        s=scheduling_fixtures.FleetTests().scenario()
        s=replace(s,spacecraft=(replace(s.spacecraft[0],reliability=.000001),s.spacecraft[1]),
                  routes=tuple(replace(e,travel_distribution=VARIABLE) for e in s.routes))
        expected=OutcomeStreams(4).traversal(s.routes[0],s.spacecraft[1],speed=1)[0]
        sim=Simulator(s,outcome_seed=4); result=sim.run(planner())
        self.assertEqual(sim.status["food"],"failed")
        self.assertEqual(sim.status["fuel"],"completed")
        self.assertEqual(sim.ledger.rows["lost"]["food"],3)
        self.assertEqual(sim.ledger.rows["delivered"]["fuel"],2)
        self.assertEqual([e[0] for e in sim.audit if e[1]=="delivery"],[1+expected])
        self.assertEqual(result.uncertainty_statistics["spacecraft_trials"],2)
        sim.assert_conservation()

    def test_fleet_survivors_synchronize_maximum_common_speed_duration(self):
        s=scheduling_fixtures.FleetTests().scenario()
        s=replace(s,routes=tuple(replace(e,travel_distribution=VARIABLE) for e in s.routes))
        out=OutcomeStreams(7)
        duration=max(out.traversal(s.routes[0],ship,speed=1)[0] for ship in s.spacecraft)
        sim=Simulator(s,outcome_seed=7); sim.run(planner())
        self.assertEqual([e[0] for e in sim.audit if e[1]=="delivery"],[1+duration]*2)
        sim.assert_conservation()

    def test_event_seed_changes_private_events_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            config=DatasetConfig(4,6,2,2,12,2,seed=123,event_seed=1)
            generate(root/"a",config); generate(root/"b",replace(config,event_seed=2))
            self.assertEqual((root/"a/initial.json").read_bytes(),(root/"b/initial.json").read_bytes())
            self.assertNotEqual((root/"a/events.private.jsonl").read_bytes(),(root/"b/events.private.jsonl").read_bytes())

    def test_probability_cache_is_bounded(self):
        travel_distribution.cache_clear()
        for i in range(300): travel_distribution(i+1,(),F(1))
        self.assertLessEqual(travel_distribution.cache_info().currsize,128)

    def test_policy_parameters_reject_nonfinite_or_invalid(self):
        for args in ({"states":0},{"states":True},{"min_survival":1.1},{"delay_weight":float("nan")}):
            with self.assertRaises(ValidationError): UncertaintyPolicy(**args)


if __name__ == "__main__": unittest.main()
