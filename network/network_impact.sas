/* ADIS network impact in SAS Viya (stage_contracts §2.2): obstacle priority + clearing order.

   Inputs (CAS Public, from network/build_network.py + snap_obstacles.py):
     KL_NET_NODES (node_id, lon, lat)          demand points = intersections, weight 1
     KL_NET_LINKS (from_node, to_node, seg_id, travel_min, ...)   directed road links
     KL_NET_FACILITIES (facility_id, node_id, ...)                hospitals, fire/EMS stations
     KL_NET_OBSTACLES (obstacle_id, road_segment_id, network_included, network_factor, ...)
   Measure: response time from the nearest facility to every intersection (multi-source shortest path via a
   super-source SRC linked to every facility at zero cost). Unreachable intersections cost &PENALTY min each.
   Scenarios: blocked segment = removed (both directions); partial = travel time x factor.
     1. base (no obstacles), all (every included obstacle), only_<i> (isolated impact of obstacle i)
     2. greedy clearing: each round clears the obstacle whose removal lowers total cost most
   All scenarios of a round are solved in ONE optNetwork.shortestPath call (by-group on scenario).
   Outputs (CAS Public, promoted + saved): KL_NET_RESULTS (one row per obstacle), KL_NET_RECOVERY (curve),
   KL_NET_PRIORITY / KL_NET_MAP (ranked, labelled rows for the VA route-clearance page). */

%let PENALTY = 30;

cas kl;
caslib _all_ assign;

proc cas;
  session kl;

  /* ---------- inputs ---------- */
  simple.numRows result=nr / table={caslib='Public', name='KL_NET_NODES'};
  nnodes = nr.numrows;
  table.fetch result=r / table={caslib='Public', name='KL_NET_OBSTACLES', where="network_included='True'"}
                    fetchVars={'obstacle_id', 'road_segment_id', 'network_factor'} to=1000 maxRows=1000;
  ids = {}; segs = {}; facs = {}; n = 0;
  do row over r.Fetch;
    n = n + 1; ids[n] = strip(row.obstacle_id); segs[n] = strip(row.road_segment_id); facs[n] = row.network_factor;
  end;
  print 'ADIS: ' || n || ' included obstacles, ' || nnodes || ' intersections';

  /* ---------- solve a list of scenarios {name=, blocked={obstacle indexes}} in one by-group call ---------- */
  function solve(scen);
    code = "data casuser.scn_list(keep=scenario) casuser.scn_raw(keep=scenario seg_id factor);"
        || " length scenario $60 seg_id $60; factor = .;";
    do s over scen;
      code = code || " scenario='" || s.name || "'; output casuser.scn_list;";
      do i over s.blocked;
        code = code || " seg_id='" || segs[i] || "'; factor=" || strip(putn(facs[i], 'best12.'))
            || "; output casuser.scn_raw;";
      end;
    end;
    code = code || " run;";
    datastep.runCode / code=code single='YES';  /* no input: run once, not once per thread */
    /* two obstacles on one segment: closed wins, else the larger slow-down */
    fedSql.execDirect / query="create table casuser.scn_def {options replace=true} as
        select scenario, seg_id, case when min(factor) = 0 then 0 else max(factor) end as factor
        from casuser.scn_raw group by scenario, seg_id";
    fedSql.execDirect / query="create table casuser.scn_links {options replace=true} as
        select s.scenario, l.from_node, l.to_node, l.travel_min * coalesce(d.factor, 1) as w
        from casuser.scn_list s cross join public.KL_NET_LINKS l
        left join casuser.scn_def d on d.scenario = s.scenario and d.seg_id = l.seg_id
        where coalesce(d.factor, 1) > 0
        union all
        select s.scenario, 'SRC' as from_node, f.node_id as to_node, 0 as w
        from casuser.scn_list s cross join public.KL_NET_FACILITIES f";
    optNetwork.shortestPath / direction='directed'
        links={caslib='casuser', name='scn_links', groupBy={'scenario'}}
        linksVar={from='from_node', to='to_node', weight='w'} source='SRC'
        outWeights={caslib='casuser', name='scn_w', replace=true};
    fedSql.execDirect / query="create table casuser.scn_cost {options replace=true} as
        select s.scenario, count(w.sink) as reached, coalesce(sum(w.path_weight), 0) as total_min
        from casuser.scn_list s left join
             (select w0.scenario, w0.sink, w0.path_weight from casuser.scn_w w0
              inner join public.KL_NET_NODES nd on nd.node_id = w0.sink) w
          on w.scenario = s.scenario
        group by s.scenario";
    table.fetch result=c / table={caslib='casuser', name='scn_cost'} to=10000 maxRows=10000;
    out = {_dict_=1};  /* string keys need a dictionary; {} alone is a list */
    do row over c.Fetch;
      cut = nnodes - row.reached;
      out[strip(row.scenario)] = {reached=row.reached, cut=cut, total=row.total_min,
                                  cost=row.total_min + &PENALTY * cut,
                                  mean=row.total_min / max(row.reached, 1)};
    end;
    return out;
  end;

  function idx3(i); return strip(putn(i, 'z3.')); end;

  /* ---------- 1. base, all, isolated impact ---------- */
  allb = {}; do i = 1 to n; allb[i] = i; end;
  scen = {{name='base', blocked={}}, {name='all', blocked=allb}};
  do i = 1 to n; scen[dim(scen) + 1] = {name='only_' || idx3(i), blocked={i}}; end;
  res = solve(scen);
  base = res['base']; allr = res['all'];
  print 'ADIS: base mean ' || base.mean || ' min, cut ' || base.cut || ' | all blocked mean ' || allr.mean || ' min, cut ' || allr.cut;

  iso = {}; isocut = {}; maxiso = 0;
  do i = 1 to n;
    o = res['only_' || idx3(i)];
    iso[i] = round(o.cost - base.cost, 0.01); isocut[i] = o.cut - base.cut;
    if iso[i] > maxiso then maxiso = iso[i];
  end;

  /* ---------- 2. greedy clearing order ---------- */
  remaining = allb; rank = {}; benefit = {}; prevcost = allr.cost;
  curve = {{step=0, cleared='', mean=allr.mean, cut=allr.cut, cost=allr.cost}};
  k = 0;
  do while (dim(remaining) > 0);
    k = k + 1; scen = {};
    do j over remaining;
      b = {}; do m over remaining; if m ne j then b[dim(b) + 1] = m; end;
      scen[dim(scen) + 1] = {name='clr' || idx3(k) || '_' || idx3(j), blocked=b};
    end;
    res = solve(scen);
    best = 0; bestcost = .;
    do j over remaining;
      o = res['clr' || idx3(k) || '_' || idx3(j)];
      if best = 0 or o.cost < bestcost then do; best = j; bestcost = o.cost; bestres = o; end;
    end;
    rank[best] = k; benefit[best] = round(prevcost - bestcost, 0.01); prevcost = bestcost;
    curve[dim(curve) + 1] = {step=k, cleared=ids[best], mean=bestres.mean, cut=bestres.cut, cost=bestres.cost};
    left = {}; do m over remaining; if m ne best then left[dim(left) + 1] = m; end;
    remaining = left;
    print 'ADIS: clear #' || k || ' = obstacle ' || best || ', saves ' || benefit[best] || ' min';
  end;

  /* ---------- 3. outputs ---------- */
  code = "data casuser.net_res; length obstacle_id $40 impact_summary $200;";
  do i = 1 to n;
    ps = 0; if maxiso > 0 then ps = round(100 * iso[i] / maxiso, 0.1);
    summ = 'Clear #' || rank[i] || ': clearing it then saves ' || strip(putn(benefit[i], '10.1'))
        || ' intersection-min of response time; on its own it adds ' || strip(putn(iso[i], '10.1'))
        || ' and cuts off ' || isocut[i] || ' intersections';
    code = code || " obstacle_id='" || ids[i] || "'; isolated_added_min=" || iso[i]
        || "; isolated_cut_off=" || isocut[i] || "; priority_score=" || ps || "; clearing_rank=" || rank[i]
        || "; clearing_benefit_min=" || benefit[i] || "; impact_summary='" || summ || "'; output;";
  end;
  code = code || " run;";
  datastep.runCode / code=code single='YES';  /* no input: run once, not once per thread */

  code = "data casuser.net_rec; length cleared_obstacle_id $40;";
  do p over curve;
    code = code || " step=" || p.step || "; cleared_obstacle_id='" || p.cleared || "'; mean_response_min="
        || p.mean || "; intersections_cut_off=" || p.cut || "; total_cost_min=" || p.cost
        || "; baseline_mean_response_min=" || base.mean || "; output;";
  end;
  code = code || " run;";
  datastep.runCode / code=code single='YES';  /* no input: run once, not once per thread */

  fedSql.execDirect / query="create table casuser.net_results {options replace=true} as
      select o.*, r.isolated_added_min, r.isolated_cut_off, r.priority_score, r.clearing_rank,
             r.clearing_benefit_min, r.impact_summary
      from public.KL_NET_OBSTACLES o left join casuser.net_res r on o.obstacle_id = r.obstacle_id";

  do t over {{src='net_results', dst='KL_NET_RESULTS'}, {src='net_rec', dst='KL_NET_RECOVERY'}};
    table.dropTable / caslib='Public' name=t.dst quiet=true;
    table.promote / caslib='casuser' name=t.src target=t.dst targetLib='Public';
    table.save / table={caslib='Public', name=t.dst} caslib='Public' name=t.dst || '.sashdat' replace=true;
  end;

  table.fetch / table={caslib='Public', name='KL_NET_RESULTS', orderBy={'clearing_rank'}}
      fetchVars={'clearing_rank', 'priority_score', 'isolated_added_min', 'isolated_cut_off',
                 'clearing_benefit_min', 'status', 'description'} to=100;
  table.fetch / table={caslib='Public', name='KL_NET_RECOVERY', orderBy={'step'}} to=100;
quit;

/* ---------- VA display tables: ranked obstacles with short labels (bar chart + map) ---------- */
proc casutil;
  droptable casdata='KL_NET_PRIORITY' incaslib='Public' quiet;
  droptable casdata='KL_NET_MAP' incaslib='Public' quiet;
quit;
data public.KL_NET_PRIORITY(promote=yes) / sessref=kl;
  set public.KL_NET_RESULTS(where=(clearing_rank ne .));
  length short $80 clear_label $90;
  short = tranwrd(tranwrd(tranwrd(label, ' Street', ' St'), ' Avenue', ' Ave'), '(simulated)', '(sim.)');
  clear_label = cats('#', clearing_rank) || ' ' || strip(short);
run;
data public.KL_NET_MAP(promote=yes) / sessref=kl;
  set public.KL_NET_PRIORITY;
run;
proc cas;
  session kl;
  do tb over {'KL_NET_PRIORITY', 'KL_NET_MAP'};
    table.save / table={caslib='Public', name=tb} caslib='Public' name=tb || '.sashdat' replace=true;
  end;
quit;

cas kl terminate;
