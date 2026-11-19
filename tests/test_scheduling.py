from dataclasses import replace
from fractions import Fraction as F
import heapq
import random
import unittest

from chronos_nexus.allocation import AllocationPolicy
from chronos_nexus.io import dumps, loads
from chronos_nexus.models import Event, Fleet, Mission, Rate, TravelOutcome
from chronos_nexus.output import Plan, Result, ScheduleStep, ScheduledJob
from chronos_nexus.planning import BaselinePlanner, Proposal
from chronos_nexus.schedule_reference import exact_schedule
from chronos_nexus.schedule_validation import released_observation, validate_schedule
from chronos_nexus.scheduling import GreedyScheduler, SchedulingLimits, schedule_quality
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError
from tests.test_simulation import world
from tests.test_allocation import famine


def tiny(horizon=8, missions=None):
    s=world(horizon)
    a=replace(s.locations[0],id="a")
    b=replace(s.locations[1],id="b")
    c=replace(b,id="c")
    edge=s.routes[0]
    routes=tuple(replace(edge,id=name,origin=u,destination=v,travel_time=t,distance=t,fuel=0,
                         risk=0,capacity=100,reverse_id=None)
                 for name,u,v,t in (("ab","a","b",1),("ba","b","a",1),("ac","a","c",5),("ca","c","a",5)))
    ship=replace(s.spacecraft[0],id="s",location="a",fuel_capacity=0,current_fuel=0,cargo_capacity=10)
    if missions is None: missions=(Mission("m","a","b","food",2,horizon,1,1),)
    return replace(s,locations=(a,b,c),routes=routes,route_count=len(routes),spacecraft=(ship,),missions=missions,
                   configuration=replace(s.configuration,planning_horizon=horizon))


def observation(s):
    return replace(Simulator(s).observation(),missions=s.missions)


def revealed(s):
    sim=Simulator(s)
    for m in s.missions:
        sim._handle("release",m.id)
    sim.queue=[e for e in sim.queue if e[4]!="release"]
    heapq.heapify(sim.queue)
    return sim


def planner(trials=0, allocation=False):
    return GreedyScheduler(allocation=allocation,allocation_policy=AllocationPolicy(reserve_minutes=0),
                           limits=SchedulingLimits(local_trials=trials,path_states=500,path_generated=1500))


def value(jobs,o):
    return schedule_quality(jobs,{m.id:m for m in o.missions},{s.id:s for s in o.spacecraft},{e.id:e for e in o.routes})[0]


class SchedulingTests(unittest.TestCase):
    def test_loading_and_route_execute_and_roundtrip(self):
        sim=Simulator(tiny())
        result=sim.run(planner())
        job=result.plan.jobs[0]
        self.assertEqual([(s.kind,s.start,s.end) for s in job.steps],[("load",0,1),("travel",1,2)])
        self.assertEqual(sim.status["m"],"completed")
        self.assertEqual(loads(dumps(result),Result),result)
        sim.assert_conservation()

    def test_reposition_before_loading(self):
        m=Mission("m","b","a","food",2,5,1,1)
        sim=Simulator(tiny(5,(m,)))
        result=sim.run(planner())
        job=result.plan.jobs[0]
        self.assertEqual([s.kind for s in job.steps],["travel","load","travel"])
        self.assertEqual(job.steps[1].location,"b")
        self.assertEqual(job.end,3)
        self.assertEqual(sim.ledger.rows["delivered"]["food"],2)
        self.assertEqual([e[-1] for e in sim.audit if e[1]=="entry"],[1,2])

    def test_multiple_jobs_chain_and_dependency(self):
        ms=(Mission("one","a","b","food",2,8,2,1),Mission("two","a","b","food",2,8,1,1))
        o=observation(tiny(missions=ms))
        proposal=planner()(o)
        self.assertEqual(len(proposal.plan.jobs),2)
        first,second=proposal.plan.jobs
        self.assertEqual(second.predecessors,(first.id,))
        self.assertEqual((first.end,second.end),(2,5))
        sim=Simulator(tiny(missions=ms)); sim.run(planner())
        self.assertEqual(set(sim.status.values()),{"completed"})
        sim.assert_conservation()

    def test_shared_occupancy_waits_for_half_open_release(self):
        ms=(Mission("one","a","b","food",2,4,2,1),Mission("two","a","b","food",2,4,1,1))
        s=tiny(4,ms)
        s=replace(s,spacecraft=(*s.spacecraft,replace(s.spacecraft[0],id="t")),
                  routes=tuple(replace(e,capacity=2) for e in s.routes))
        proposal=planner()(observation(s))
        self.assertEqual([j.end for j in proposal.plan.jobs],[2,3])
        validate_schedule(observation(s),proposal)
        sim=Simulator(s); sim.run(planner())
        self.assertTrue(all(e[-1]<=2 for e in sim.audit if e[1]=="entry"))
        self.assertEqual(set(sim.status.values()),{"completed"})

    def test_fuel_refill_at_intermediate_site(self):
        s=tiny(missions=(Mission("m","a","c","food",2,8,1,1),))
        a,b,c=s.locations
        b=replace(b,refueling=True)
        routes=(replace(s.routes[0],fuel=2),replace(s.routes[0],id="bc",origin="b",destination="c",fuel=2))
        s=replace(s,locations=(a,b,c),routes=routes,route_count=2,
                  spacecraft=(replace(s.spacecraft[0],current_fuel=2,fuel_capacity=2),))
        sim=Simulator(s); result=sim.run(planner())
        self.assertEqual([x.kind for x in result.plan.jobs[0].steps],["load","travel","refuel","travel"])
        self.assertEqual(result.statistics["fuel_consumed"].value,4)
        self.assertEqual(sim.ships["s"].current_fuel,0)
        self.assertEqual(sim.status["m"],"completed")
        sim.assert_conservation()

    def test_reposition_refuel_and_cargo_fuel_share_stock(self):
        s=tiny(missions=(Mission("m","b","a","fuel",3,8,1,1),))
        s=replace(s,routes=tuple(replace(e,fuel=1) for e in s.routes),
                  spacecraft=(replace(s.spacecraft[0],fuel_capacity=2,current_fuel=0),))
        sim=Simulator(s); result=sim.run(planner())
        self.assertEqual(sim.status["m"],"completed")
        self.assertEqual(result.statistics["fuel_consumed"].value,2)
        self.assertEqual(result.accounting["delivered"]["fuel"],3)
        sim.assert_conservation()

    def test_loading_time_availability_capability_and_impossible_missions(self):
        s=tiny()
        variants=[replace(s,missions=(replace(s.missions[0],deadline=1),)),
                  replace(s,spacecraft=(replace(s.spacecraft[0],availability_time=8),)),
                  replace(s,missions=(replace(s.missions[0],cargo_amount=11),)),
                  replace(s,missions=(replace(s.missions[0],required_capabilities=("cold",)),)),
                  replace(s,routes=tuple(replace(e,available=False) for e in s.routes)),
                  replace(s,routes=tuple(replace(e,fuel=1) for e in s.routes))]
        for scenario in variants:
            self.assertEqual(planner()(observation(scenario)).plan.jobs,())

    def test_already_carried_cargo_uses_volume_and_is_preserved(self):
        s=tiny()
        s=replace(s,spacecraft=(replace(s.spacecraft[0],cargo={"fuel":9}),))
        self.assertEqual(planner()(observation(s)).plan.jobs,())
        s=replace(s,spacecraft=(replace(s.spacecraft[0],cargo={"fuel":8}),))
        sim=Simulator(s); sim.run(planner())
        self.assertEqual(sim.ships["s"].cargo,{"fuel":8})
        sim.assert_conservation()

    def test_storage_overflow_is_rejected_by_independent_validator(self):
        s=tiny(); b=s.locations[1]
        b=replace(b,resources={**b.resources,"food":replace(b.resources["food"],capacity=100)})
        s=replace(s,locations=(s.locations[0],b,s.locations[2]))
        self.assertEqual(planner()(observation(s)).plan.jobs,())

    def test_local_search_improves_weighted_value(self):
        ms=(Mission("long","a","c","food",1,6,5,1),Mission("short1","a","b","food",1,4,3,1),
            Mission("short2","a","b","food",1,8,3,1))
        o=observation(tiny(8,ms))
        greedy=planner()(o)
        improved_planner=planner(6); improved=improved_planner(o)
        self.assertEqual(value(greedy.plan.jobs,o),5)
        self.assertEqual(value(improved.plan.jobs,o),6)
        self.assertGreater(improved_planner.scheduling_statistics["accepted_moves"],0)

    def test_local_search_invalid_and_worse_moves_roll_back(self):
        o=observation(tiny()); p=planner(); incumbent=p(o)
        job=incumbent.plan.jobs[0]
        travel=job.steps[-1]
        invalid=replace(incumbent,plan=replace(incumbent.plan,jobs=(replace(job,steps=(*job.steps[:-1],replace(travel,end=travel.end+1))),)))
        before=dumps(incumbent.plan)
        self.assertIs(p.try_improvement(o,incumbent,invalid),incumbent)
        empty=replace(incumbent,plan=replace(incumbent.plan,jobs=()))
        self.assertIs(p.try_improvement(o,incumbent,empty),incumbent)
        self.assertEqual(dumps(incumbent.plan),before)
        self.assertEqual(p.scheduling_statistics["rollbacks"],2)

    def test_bounds_are_reported_without_infeasibility_claim(self):
        o=observation(tiny())
        p=GreedyScheduler(allocation=False,limits=SchedulingLimits(path_states=1,local_trials=0))
        proposal=p(o)
        self.assertEqual(proposal.plan.jobs,())
        self.assertGreater(p.scheduling_statistics["incomplete_paths"],0)

    def test_transaction_rollback_and_downstream_reservation_release(self):
        ms=(Mission("one","a","b","food",2,8,2,1),Mission("two","a","b","food",2,8,1,1))
        sim=revealed(tiny(missions=ms)); p=planner()
        initial=p(sim.observation()); sim.submit(initial)
        first=initial.plan.jobs[0]
        before=(dict(sim.scheduling.pending),list(sim.reservations.entries),sim.observation(),dict(sim.status))
        bad=replace(first,id="replacement",steps=tuple(replace(x,end=x.end+1) for x in first.steps))
        with self.assertRaises(ValidationError):
            sim.submit(Proposal(Plan(sim.version,sim.time,jobs=(bad,),cancel_jobs=(first.id,))))
        self.assertEqual((dict(sim.scheduling.pending),list(sim.reservations.entries),sim.observation(),dict(sim.status)),before)
        sim.submit(Proposal(Plan(sim.version,sim.time,cancel_jobs=(first.id,))))
        self.assertEqual(sim.scheduling.pending,{})
        self.assertEqual(sim.scheduling.holds,{})
        self.assertEqual(sim.reservations.entries,[])
        self.assertEqual(sim.observation().locations[0].resources["food"].stock,100)

    def test_missing_downstream_dependency_is_rejected(self):
        ms=(Mission("one","a","b","food",2,8,2,1),Mission("two","a","b","food",2,8,1,1))
        o=observation(tiny(missions=ms)); proposal=planner()(o)
        first,second=proposal.plan.jobs
        bad=replace(proposal,plan=replace(proposal.plan,jobs=(first,replace(second,predecessors=()))))
        with self.assertRaisesRegex(ValidationError,"dependency"): validate_schedule(o,bad)

    def test_higher_priority_replacement_is_atomic_and_stale_start_is_ignored(self):
        s=tiny(missions=(Mission("low","a","b","food",2,8,1,1),))
        s=replace(s,spacecraft=(replace(s.spacecraft[0],availability_time=3),))
        sim=revealed(s); p=planner()
        original=p(sim.observation()); sim.submit(original)
        old_id=original.plan.jobs[0].id
        high=Mission("high","a","b","food",2,6,5,1)
        sim.missions[high.id],sim.status[high.id]=high,"pending"
        sim._push(high.deadline,2,high.id,"deadline",high.id)
        updated=p(sim.observation())
        self.assertIn(old_id,updated.plan.cancel_jobs)
        sim.submit(updated)
        self.assertNotIn(old_id,sim.scheduling.pending)
        self.assertEqual(sum(q for _,v,r,q,_ in sim.scheduling.withdrawals() if r=="food"),4)
        result=sim.run(p)
        self.assertEqual(set(sim.status.values()),{"completed"})
        self.assertEqual(len([e for e in sim.audit if e[1]=="departure"]),2)
        self.assertNotIn(old_id,{j.id for j in result.plan.jobs})
        self.assertTrue(any("high" in r.repaired for r in result.plan.replanning))
        sim.assert_conservation()

    def test_future_consumption_is_reserved_and_private_futures_stay_hidden(self):
        s=tiny(); a=s.locations[0]
        a=replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=3,consumption=Rate(1))})
        s=replace(s,locations=(a,*s.locations[1:]),spacecraft=(replace(s.spacecraft[0],availability_time=2),))
        self.assertEqual(planner()(observation(s)).plan.jobs,())
        base=tiny()
        other=replace(base,events=(Event("hidden",6,"spacecraft_destroyed","s",1),))
        self.assertEqual(planner()(observation(base)),planner()(observation(other)))

    def test_new_job_cannot_spend_retained_future_consumption_buffer(self):
        reserved=Mission("reserved","a","b","food",2,12,1,1)
        s=tiny(12,(reserved,)); a=s.locations[0]
        a=replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=12,consumption=Rate(1))})
        s=replace(s,locations=(a,*s.locations[1:]),
                  spacecraft=(replace(s.spacecraft[0],availability_time=10),replace(s.spacecraft[0],id="t")))
        sim=revealed(s)
        first=planner()(replace(sim.observation(),spacecraft=(s.spacecraft[0],)))
        sim.submit(first)
        new=Mission("new","a","b","food",2,3,1,1)
        sim.missions[new.id],sim.status[new.id]=new,"pending"
        job=ScheduledJob("new-job",("t",),{"new":"t"},
                         (ScheduleStep("load",0,1,"a"),ScheduleStep("travel",1,2,"a","ab")))
        with self.assertRaisesRegex(ValidationError,"stock"):
            sim.submit(Proposal(Plan(sim.version,0,jobs=(job,))))

    def test_active_operation_cannot_be_replaced(self):
        sim=Simulator(tiny()); p=planner(); checked=[]
        def watch(o):
            if o.active_job_ids:
                before=sim.observation()
                with self.assertRaisesRegex(ValidationError,"unstarted"):
                    sim.submit(Proposal(Plan(o.version,o.time,cancel_jobs=tuple(o.active_job_ids))))
                self.assertEqual(before,sim.observation())
                checked.append(True)
            return p(o)
        sim.run(watch)
        self.assertTrue(checked)

    def test_delay_invalidates_downstream_without_capacity_overbooking(self):
        ms=(Mission("one","a","b","food",2,8,2,1),Mission("two","a","b","food",2,8,1,1))
        s=tiny(missions=ms)
        dist=(TravelOutcome(Rate(1,2),Rate(1,2)),TravelOutcome(Rate(3,2),Rate(1,2)))
        s=replace(s,routes=tuple(replace(e,travel_time=2,capacity=2,travel_distribution=dist) for e in s.routes))
        sim=Simulator(s,outcome_seed=0); result=sim.run(planner())
        self.assertTrue(any(e[1]=="invalidated" and e[2]=="two" for e in sim.audit))
        self.assertTrue(all(e[-1]<=2 for e in sim.audit if e[1]=="entry"))
        self.assertFalse(sim.rejected_plans)
        sim.assert_conservation()

    def test_allocation_request_can_use_a_repositioned_ship(self):
        s=tiny(8,())
        a,b,c=s.locations
        a=replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=0,consumption=Rate(1))})
        c=replace(c,resources={**c.resources,"food":replace(c.resources["food"],stock=0)})
        s=replace(s,locations=(a,b,c))
        sim=Simulator(s); result=sim.run(planner(allocation=True))
        self.assertTrue(result.plan.transport_requests)
        self.assertEqual(result.plan.jobs[0].steps[0].kind,"travel")
        self.assertGreater(result.accounting["delivered"]["food"],0)
        sim.assert_conservation()

    def test_unexecutable_allocation_remains_unmet_without_mission_churn(self):
        s=famine()
        s=replace(s,spacecraft=(replace(s.spacecraft[0],fuel_capacity=0,current_fuel=0),))
        sim=Simulator(s); result=sim.run(planner(allocation=True))
        self.assertEqual(result.plan.transport_requests,())
        row=result.plan.allocation_demands[0]
        self.assertEqual((row.demand,row.relaxed,row.requested,row.scheduled,row.unmet),(10,10,0,0,10))
        self.assertEqual(result.scheduling_statistics["calls"],1)

    def test_committed_proactive_job_is_not_reissued_at_loading_completion(self):
        sim=Simulator(famine()); result=sim.run(planner(allocation=True))
        self.assertEqual(len(result.plan.transport_requests),1)
        self.assertEqual(result.accounting["shortage"]["food"],0)
        self.assertFalse(sim.rejected_plans)


class FleetTests(unittest.TestCase):
    def scenario(self, missions=None):
        if missions is None:
            missions=(Mission("food","a","b","food",3,8,2,1,("cold",)),
                      Mission("fuel","a","b","fuel",2,8,1,1,("tank",)))
        s=tiny(8,missions)
        ships=(replace(s.spacecraft[0],cargo_capacity=3,speed=2,capabilities=("cold",)),
               replace(s.spacecraft[0],id="t",cargo_capacity=2,speed=1,capabilities=("tank",)))
        return replace(s,spacecraft=ships,fleets=(Fleet("fleet",("s","t"),True),),
                       routes=tuple(replace(e,travel_time=2,capacity=5) for e in s.routes))

    def test_whole_mission_partitions_common_speed_and_occupancy(self):
        sim=Simulator(self.scenario()); result=sim.run(planner())
        j=result.plan.jobs[0]
        self.assertEqual(j.fleet_id,"fleet")
        self.assertEqual(j.cargo_assignments,{"food":"s","fuel":"t"})
        self.assertEqual(j.steps[-1].end-j.steps[-1].start,2)
        self.assertEqual(set(sim.status.values()),{"completed"})
        self.assertTrue(all(e[-1]==5 for e in sim.audit if e[1]=="entry"))
        sim.assert_conservation()

    def test_no_indivisible_mission_splitting_across_members(self):
        s=self.scenario((Mission("too_big","a","b","food",5,8,1,1),))
        self.assertEqual(planner()(observation(s)).plan.jobs,())

    def test_idle_member_still_occupies_one_and_membership_is_complete(self):
        s=self.scenario((Mission("food","a","b","food",3,8,1,1,("cold",)),))
        o=observation(s); proposal=planner()(o)
        j=proposal.plan.jobs[0]
        with self.assertRaisesRegex(ValidationError,"membership"):
            validate_schedule(o,replace(proposal,plan=replace(proposal.plan,jobs=(replace(j,spacecraft_ids=("s",)),))))
        s=replace(s,routes=tuple(replace(e,capacity=3) for e in s.routes))
        self.assertEqual(planner()(observation(s)).plan.jobs,())

    def test_individual_fuel_is_not_pooled(self):
        s=self.scenario()
        s=replace(s,spacecraft=(replace(s.spacecraft[0],fuel_capacity=2,current_fuel=2),s.spacecraft[1]),
                  routes=tuple(replace(e,fuel=1) for e in s.routes))
        self.assertEqual(planner()(observation(s)).plan.jobs,())

    def test_member_loss_does_not_invent_replacement_or_lose_survivor_cargo(self):
        s=self.scenario()
        s=replace(s,events=(Event("destroy",2,"spacecraft_destroyed","s",1),))
        sim=Simulator(s); sim.run(planner())
        self.assertEqual(sim.status["food"],"failed")
        self.assertEqual(sim.status["fuel"],"completed")
        self.assertEqual(sim.ledger.rows["lost"]["food"],3)
        self.assertEqual(sim.ledger.rows["delivered"]["fuel"],2)
        sim.assert_conservation()

    def test_member_pause_holds_group_and_late_cargo_is_conserved(self):
        s=self.scenario()
        s=replace(s,events=(Event("pause",2,"mechanical_failure","s",1,recovery_time=7),))
        sim=Simulator(s); sim.run(planner())
        delivery=[e[0] for e in sim.audit if e[1]=="delivery"]
        self.assertEqual(delivery,[8,8])
        sim.assert_conservation()

    def test_destroying_paused_member_releases_surviving_group(self):
        s=self.scenario()
        s=replace(s,events=(Event("pause",2,"mechanical_failure","s",1,recovery_time=7),
                            Event("destroy",3,"spacecraft_destroyed","s",1)))
        sim=Simulator(s); sim.run(planner())
        self.assertEqual(sim.status["food"],"failed")
        self.assertEqual(sim.status["fuel"],"completed")
        self.assertEqual([e[0] for e in sim.audit if e[1]=="delivery"],[4])
        sim.assert_conservation()


class ExactSchedulingTests(unittest.TestCase):
    def test_seeded_tiny_cases_bound_heuristic_quality(self):
        rng=random.Random(707)
        for _ in range(10):
            missions=tuple(Mission(str(i),"a" if rng.randrange(2) else "b","b" if i%2==0 else "a",
                                   "food",rng.randrange(1,4),rng.randrange(2,6),rng.randrange(1,6),1) for i in range(2))
            s=tiny(5,missions)
            s=replace(s,spacecraft=(*s.spacecraft,replace(s.spacecraft[0],id="t",location="b")),
                      routes=tuple(replace(e,capacity=3) for e in s.routes))
            o=observation(s)
            reference=exact_schedule(o)
            self.assertTrue(reference.complete)
            validate_schedule(o,Proposal(Plan(o.version,o.time,jobs=reference.jobs)))
            greedy=planner()(o); improved=planner(2)(o)
            self.assertLessEqual(value(greedy.plan.jobs,o),value(improved.plan.jobs,o))
            self.assertLessEqual(value(improved.plan.jobs,o),reference.value)
            validate_schedule(o,improved)
    def test_exact_value_and_greedy_quality(self):
        ms=(Mission("long","a","c","food",1,6,5,1),Mission("short1","a","b","food",1,4,3,1),
            Mission("short2","a","b","food",1,8,3,1))
        o=observation(tiny(8,ms))
        reference=exact_schedule(o)
        self.assertTrue(reference.complete)
        self.assertEqual(reference.value,6)
        validate_schedule(o,Proposal(Plan(o.version,o.time,jobs=reference.jobs)))
        self.assertEqual(value(planner(6)(o).plan.jobs,o),reference.value)
        baseline=BaselinePlanner()(o)
        self.assertEqual(sum(next(m.priority*m.importance for m in ms if m.id==a.mission_id) for a in baseline.plan.assignments),5)

    def test_exact_shared_capacity_and_insufficient_supply(self):
        ms=(Mission("one","a","b","food",2,3,2,1),Mission("two","a","b","food",2,3,1,1))
        s=tiny(3,ms); a=s.locations[0]
        a=replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=3)})
        s=replace(s,locations=(a,*s.locations[1:]),spacecraft=(*s.spacecraft,replace(s.spacecraft[0],id="t")),
                  routes=tuple(replace(e,capacity=2) for e in s.routes))
        o=observation(s); reference=exact_schedule(o)
        self.assertTrue(reference.complete)
        self.assertEqual(reference.value,2)
        validate_schedule(o,Proposal(Plan(o.version,0,jobs=reference.jobs)))

    def test_exact_refuel_and_reposition(self):
        s=tiny(5,(Mission("m","b","a","food",1,5,1,1),))
        s=replace(s,routes=tuple(replace(e,fuel=1) for e in s.routes),
                  spacecraft=(replace(s.spacecraft[0],fuel_capacity=2,current_fuel=0),))
        o=observation(s); reference=exact_schedule(o)
        self.assertTrue(reference.complete)
        self.assertEqual(reference.value,1)
        validate_schedule(o,Proposal(Plan(o.version,0,jobs=reference.jobs)))

    def test_exact_limit_never_claims_optimality(self):
        result=exact_schedule(observation(tiny()),max_states=1)
        self.assertFalse(result.complete)
        with self.assertRaises(ValidationError): exact_schedule(observation(tiny(30)))


if __name__=="__main__": unittest.main()
