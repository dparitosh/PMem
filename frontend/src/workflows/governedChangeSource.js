import {apiClient, dataPipelineAPI} from '../services/apiClient';
import {buildSemanticServiceUrl} from '../config';
import {selectSourceWorkflow} from './importPresentation';

export async function stageGovernedChangeSource(taskId, form, profile, options) {
  const standard = profile.profile === 'ap242-step-mbd' ? 'ap242' : profile.profile;
  const definitions = await dataPipelineAPI.definitions({timeout: 15000, signal: options.signal});
  const approved = selectSourceWorkflow(definitions.data?.definitions, standard);
  form.set('job_id', approved.job_id);
  form.set('job_version', approved.version);
  form.set('profile', profile.profile);
  form.set('source_system', profile.sourceSystem);
  const {data} = await apiClient.post(
    buildSemanticServiceUrl('ingestion', `/api/v1/import/changes/${encodeURIComponent(taskId)}/governed-source`),
    form, options,
  );
  if (data?.task_id !== taskId || data.status !== 'staged') {
    throw new Error('Could not confirm the staged import source.');
  }
  return data;
}
