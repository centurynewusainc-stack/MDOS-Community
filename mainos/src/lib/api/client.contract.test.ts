import {
  docAPI,
  settingsAPI,
  sourceAPI,
  workflowAPI,
  type AIContentPolicy,
  type AIExecutionMode,
  type ConnectorCapabilities,
  type Document,
  type DocumentProcessingState,
  type DocumentVersion,
  type IngestionJob,
  type ParseArtifact,
  type SourceFile,
} from "./client.ts";

type TextToTasksPayload = Parameters<typeof workflowAPI.textToTasks>[1];

const trustedMessageReference: TextToTasksPayload = {
  project_id: "project-id",
  conversation_id: "conversation-id",
  message_id: "message-id",
};

void trustedMessageReference;

const untrustedClientText: TextToTasksPayload = {
  project_id: "project-id",
  conversation_id: "conversation-id",
  message_id: "message-id",
  // @ts-expect-error Untrusted client text is not part of the server-verified contract.
  content: "client-controlled answer",
};

void untrustedClientText;

type CapabilityResult = Awaited<ReturnType<typeof sourceAPI.capabilities>>;
type SourceFilesResult = Awaited<ReturnType<typeof sourceAPI.files>>;
type SourceSyncResult = Awaited<ReturnType<typeof sourceAPI.sync>>;
type SourceJobResult = Awaited<ReturnType<typeof sourceAPI.job>>;
type LatestSourceJobResult = Awaited<ReturnType<typeof sourceAPI.latestJob>>;
type DocumentVersionsResult = Awaited<ReturnType<typeof docAPI.listVersions>>;
type RestoredDocumentResult = Awaited<ReturnType<typeof docAPI.restoreVersion>>;
type ParseArtifactsResult = Awaited<ReturnType<typeof docAPI.parseArtifacts>>;
type DocumentProcessingResult = Awaited<ReturnType<typeof docAPI.processing>>;
type DocumentProcessingRetryResult = Awaited<ReturnType<typeof docAPI.retryProcessing>>;
type Equal<Left, Right> =
  (<Value>() => Value extends Left ? 1 : 2) extends <Value>() => Value extends Right ? 1 : 2
    ? true
    : false;
type Assert<Condition extends true> = Condition;
type ParseArtifactStatusContract = Assert<Equal<ParseArtifact["status"], string>>;

const capabilitiesContract: CapabilityResult = {} as ConnectorCapabilities;
const sourceFilesContract: SourceFilesResult = [] as SourceFile[];
const sourceSyncContract: SourceSyncResult = {} as IngestionJob;
const sourceJobContract: SourceJobResult = {} as IngestionJob;
const latestSourceJobContract: LatestSourceJobResult = null as IngestionJob | null;
const documentVersionsContract: DocumentVersionsResult = [] as DocumentVersion[];
const restoredDocumentContract: RestoredDocumentResult = {} as Document;
const parseArtifactsContract: ParseArtifactsResult = [] as ParseArtifact[];
const documentProcessingContract: DocumentProcessingResult = {} as DocumentProcessingState;
const documentProcessingRetryContract: DocumentProcessingRetryResult =
  {} as DocumentProcessingState;

void capabilitiesContract;
void sourceFilesContract;
void sourceSyncContract;
void sourceJobContract;
void latestSourceJobContract;
void documentVersionsContract;
void restoredDocumentContract;
void parseArtifactsContract;
void documentProcessingContract;
void documentProcessingRetryContract;
const parseArtifactStatusContract: ParseArtifactStatusContract = true;
void parseArtifactStatusContract;

const restoreVersionArguments: Parameters<typeof docAPI.restoreVersion> = [
  "organization-id",
  "document-id",
  "version-id",
];
void restoreVersionArguments;

const deploymentReason: ConnectorCapabilities["local_directory"]["reason"] = "private_profile";
void deploymentReason;
const connectorStatus: ConnectorCapabilities["local_directory"]["status"] =
  "safe_traversal_unavailable";
void connectorStatus;

type ListedDocument = Awaited<ReturnType<typeof docAPI.list>>[number];
const effectivePolicy: ListedDocument["effective_ai_content_policy"] = "local_only";
void effectivePolicy;

const aiModePayload: Parameters<typeof settingsAPI.updateAIExecution>[1] = {
  ai_mode: "local" satisfies AIExecutionMode,
  local_ai_base_url: "http://127.0.0.1:11434/v1",
  local_ai_model: "local-model",
};

const documentPolicy: Parameters<typeof docAPI.updateAIContentPolicy>[2] =
  "local_only" satisfies AIContentPolicy;

void aiModePayload;
void documentPolicy;
