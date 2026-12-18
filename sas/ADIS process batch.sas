/* ADIS process batch
   New drone tiles in CAS  ->  champion model from SAS Model Manager  ->  score  ->  obstacles  ->  consolidated
   obstacle table in CAS, ready for SAS Visual Analytics, the network step and any GIS.

   The work runs on the CAS server (gateway action set) with the same Python code as the field laptop:
   adis_process_batch.py and the ADIS modules it loads sit next to this program in My Folder. */

%let project = ADIS - Road Blockage Segmentation;   /* Model Manager project: its champion does the scoring */
%let reset   = 1;                                   /* 1 = rebuild the obstacle table from all tiles (demo); 0 = only new batches */
%let base    = %sysfunc(getoption(servicesbaseurl));

/* 1. Locate the ADIS batch code in My Folder (SAS Content) */
filename mf temp;
proc http url="&base/folders/folders/@myFolder/members?limit=200" method="GET"
          oauth_bearer=sas_services clear_cookies no_cookies out=mf;
run;
libname mf json fileref=mf;
data _null_;
  set mf.items;
  if name = 'adis_process_batch.py' then call symputx('pyuri', uri);
run;

/* 2. Run it on CAS: champion from Model Manager -> score new tiles -> measure & map -> consolidate */
cas adis;
proc cas;
  session adis;
  loadactionset 'gateway';

  /* Tiles in memory? If CAS restarted, reload them from the saved copy */
  table.tableExists result=e / caslib='Public' name='KL_TILES';
  if e.exists = 0 then do;
    table.loadTable / caslib='Public' path='KL_TILES.sashdat' casOut={caslib='Public', name='KL_TILES'} promote=true;
  end;

  /* Runs the user's own adis_process_batch.py from their SAS Content My Folder (found in step 1). */
  code = 'import os, requests; '
      || 'PARAMS = {"project": "' || "&project" || '", "reset": ' || "&reset" || ', "base": "' || "&base" || '"}; '
      || 'exec(requests.get("' || "&base&pyuri" || '/content", '
      || 'headers={"Authorization": "Bearer " + os.environ["SAS_CLIENT_TOKEN"]}).text)';
  gateway.runLang / code=code lang='python' single='YES';

  /* 3. Publish: shared tables for VA, the network step and any GIS */
  do t over {'KL_OBSTACLES', 'KL_REVIEW_QUEUE', 'KL_EVENTS', 'KL_BATCH_RUNS'};
    table.tableExists result=e / caslib='casuser' name=t;
    if e.exists then do;
      table.dropTable / caslib='Public' name=t quiet=true;
      table.promote / caslib='casuser' name=t target=t targetLib='Public';
      table.save / table={caslib='Public', name=t} caslib='Public' name=t || '.sashdat' replace=true;
    end;
  end;
  table.fetch / table={caslib='Public', name='KL_OBSTACLES'}
      fetchVars={'type', 'status', 'confidence', 'footprint_area_m2', 'description'} to=20;
quit;
cas adis terminate;
