import * as fs from 'node:fs';
import * as path from 'node:path';
import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as cf from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as acm from 'aws-cdk-lib/aws-certificatemanager';
import * as route53 from 'aws-cdk-lib/aws-route53';
import * as targets from 'aws-cdk-lib/aws-route53-targets';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as ecr_assets from 'aws-cdk-lib/aws-ecr-assets';
import * as ecr from 'aws-cdk-lib/aws-ecr';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as sagemaker from 'aws-cdk-lib/aws-sagemaker';
import * as appscaling from 'aws-cdk-lib/aws-applicationautoscaling';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';

interface AppStackProps extends cdk.StackProps {
  domainName: string;
  zoneName: string;
  hostedZoneId: string;
  /** Custom-domain TLS cert (us-east-1). Required unless preview=true. */
  certificate?: acm.ICertificate;
  /**
   * Preview mode: no custom domain, no ACM cert, no Route 53 records, and
   * the Basic Auth users map falls back to a single placeholder credential
   * if no users file is found. Lets `cdk synth` run with nothing configured.
   * The Lambda container image and every other resource are still
   * built/deployed normally in preview mode.
   */
  preview?: boolean;
}

/**
 * The application stack: S3 (site + data), the FastAPI backend as a Lambda
 * container image, and a CloudFront distribution that fronts all three
 * behind a multi-user Basic Auth gate (a viewer-request CloudFront Function
 * attached to every behavior) that also enforces per-user audio isolation
 * on /audio/*.
 */
export class AppStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: AppStackProps) {
    super(scope, id, props);

    const preview = props.preview ?? false;

    if (!preview && !props.certificate) {
      throw new Error('AppStack requires a certificate unless preview=true');
    }

    // --- Buckets -----------------------------------------------------
    const siteBucket = new s3.Bucket(this, 'SiteBucket', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    const dataBucket = new s3.Bucket(this, 'DataBucket', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    // Presigned browser PUT uploads (sub-project 2) go straight from the
    // browser to this bucket, so the bucket itself -- not CloudFront, which
    // isn't in that request path -- must answer the preflight OPTIONS with
    // CORS headers. Scoped to the app's own origin only.
    dataBucket.addCorsRule({
      allowedMethods: [s3.HttpMethods.PUT, s3.HttpMethods.GET, s3.HttpMethods.HEAD],
      allowedOrigins: [`https://${props.domainName}`],
      allowedHeaders: ['*'],
      maxAge: 3000,
    });

    // --- Basic Auth CloudFront Function -------------------------------
    // Per-user credentials come from a gitignored users file at synth/deploy
    // time only — never hardcoded, never committed. See functions/basic-auth.js.
    //
    // File format: one `username:password` per line (split on the FIRST
    // colon — a password may itself contain colons). Blank lines and lines
    // starting with `#` are ignored. Default path is the repo-root
    // `.users.deploy` (gitignored), overridable via TAMLIL_USERS_FILE.
    const usersFilePath = process.env.TAMLIL_USERS_FILE ?? path.join(__dirname, '..', '..', '.users.deploy');

    const users: Record<string, string> = {};
    if (fs.existsSync(usersFilePath)) {
      const lines = fs.readFileSync(usersFilePath, 'utf-8').split('\n');
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line || line.startsWith('#')) continue;
        const sepIndex = line.indexOf(':');
        if (sepIndex <= 0) continue; // malformed line (no colon, or empty username) — skip
        const username = line.slice(0, sepIndex).trim();
        const password = line.slice(sepIndex + 1).trim();
        if (!username || !password) continue;
        // Usernames must be lowercase slugs: the backend's per-user storage
        // prefix (users/<user>/) is slug-validated, so a non-slug username
        // would authenticate at the edge but 400 on every API call. Fail the
        // deploy loudly instead of shipping a silently-broken account.
        if (!/^[a-z0-9_-]+$/.test(username)) {
          throw new Error(
            `Invalid username "${username}" in the users file: usernames must match ` +
              `^[a-z0-9_-]+$ (lowercase letters, digits, hyphen, underscore).`,
          );
        }
        users[username] = password;
      }
    }

    if (Object.keys(users).length === 0 && !preview) {
      throw new Error(
        `No users found. Set TAMLIL_USERS_FILE to a file with one "username:password" line per ` +
          `user (default: repo-root .users.deploy, gitignored — see DEPLOY.md), or set preview:true ` +
          `(e.g. via bin/app.ts) to synth without it.`,
      );
    }

    // Preview falls back to a single guessable placeholder credential purely
    // so `cdk synth` can run with nothing configured. This is a synth/validation
    // convenience ONLY — preview stacks carry a distinct id
    // ('TamlilAppPreview' in bin/app.ts, so they can't clobber production),
    // have no custom domain/cert/DNS, and must never be deployed.
    const usersMap: Record<string, string> =
      Object.keys(users).length > 0 ? users : { preview: 'preview' };

    // Key by the exact `"Basic <base64(user:pass)>"` header value the edge
    // function will see, mapped to the plain username.
    const usersJson: Record<string, string> = {};
    for (const [username, password] of Object.entries(usersMap)) {
      const b64 = Buffer.from(`${username}:${password}`, 'utf-8').toString('base64');
      usersJson[`Basic ${b64}`] = username;
    }

    const basicAuthSourcePath = path.join(__dirname, '..', 'functions', 'basic-auth.js');
    const basicAuthSource = fs
      .readFileSync(basicAuthSourcePath, 'utf-8')
      // Replacement passed as a function (not a string) so that a username
      // containing a literal "$" can never be misinterpreted as a special
      // String.replaceAll pattern (e.g. "$&").
      .replaceAll('__USERS_JSON__', () => JSON.stringify(usersJson));

    const basicAuthFn = new cf.Function(this, 'BasicAuth', {
      code: cf.FunctionCode.fromInline(basicAuthSource),
      runtime: cf.FunctionRuntime.JS_2_0,
      comment: 'HTTP Basic Auth gate — applied to every behavior',
    });
    const basicAuthAssociation: cf.FunctionAssociation = {
      function: basicAuthFn,
      eventType: cf.FunctionEventType.VIEWER_REQUEST,
    };

    // Shared secret that CloudFront injects as an `x-origin-verify` header on
    // every request to the Lambda origin; the FastAPI app rejects any request
    // without it. This is what keeps the (AuthType NONE) Function URL from being
    // usable directly, bypassing the edge Basic Auth gate. From env at deploy
    // time only — never committed.
    const originSecretEnv = process.env.TAMLIL_ORIGIN_SECRET;
    if (!originSecretEnv && !preview) {
      throw new Error(
        'TAMLIL_ORIGIN_SECRET must be set to synth/deploy AppStack ' +
          '(set preview:true to synth without it).',
      );
    }
    const originSecret = originSecretEnv ?? 'preview-origin-secret';

    // --- SageMaker async inference endpoint (GPU worker, sub-project 2 /
    // Phase B) ------------------------------------------------------------
    // No stable L2 exists for SageMaker async endpoints, so this whole
    // section is built from L1 Cfn* resources directly.

    // The worker image (faster-whisper + pyannote, CUDA base) for the
    // ml.g5.xlarge (x86_64 + GPU) deploy target. Unlike the Api Lambda, the
    // worker image is NOT a CDK DockerImageAsset: SageMaker only accepts a
    // Docker v2-schema-2 image manifest and REJECTS the OCI manifest
    // ("Unsupported manifest media type application/vnd.oci.image.manifest.
    // v1+json") that the local Docker (BuildKit + containerd image store)
    // produces -- which is what a DockerImageAsset would push. Lambda accepts
    // OCI so its asset is fine; SageMaker does not. So the worker image is
    // built, pushed, and manifest-converted to v2-schema-2 into a dedicated,
    // stable-named ECR repo by infra/scripts/push-worker-image.sh BEFORE
    // `cdk deploy`, and referenced here by tag (passed as CDK context
    // `workerImageTag`; the push script prints it). synth falls back to a
    // placeholder tag so it stays offline. The repo is referenced (not
    // created) here so the image can be pushed before the stack update that
    // creates SmModel needs it.
    const workerRepo = ecr.Repository.fromRepositoryName(this, 'WorkerRepo', 'tamlil-worker');
    // The tag is a content hash produced by push-worker-image.sh and threaded
    // in as context by deploy.sh. A real deploy MUST supply it: silently
    // defaulting to something like ':latest' (which the push pipeline never
    // creates) would point CfnModel at a nonexistent image and fail at model/
    // endpoint creation -- exactly the failure class this whole change fixes.
    // Only preview/synth may fall back to a placeholder (no image is pulled).
    const workerImageTag = this.node.tryGetContext('workerImageTag') as string | undefined;
    if (!workerImageTag && !preview) {
      throw new Error(
        'workerImageTag context is required for a real deploy. Deploy via ' +
          'infra/scripts/deploy.sh (it builds the worker image and passes ' +
          '--context workerImageTag=<tag>). Set preview:true to synth without it.',
      );
    }
    const workerImageUri = workerRepo.repositoryUriForTag(workerImageTag ?? 'preview-placeholder');

    // Execution role SageMaker assumes to run the endpoint: read/write the
    // data bucket (job input, transcript/audio output, sm-output/), pull the
    // worker image from its asset ECR repo, and write CloudWatch logs.
    // Deliberately NOT the AmazonSageMakerFullAccess managed policy (far too
    // broad for a single-purpose worker role).
    const smExecutionRole = new iam.Role(this, 'SmExecutionRole', {
      assumedBy: new iam.ServicePrincipal('sagemaker.amazonaws.com'),
    });
    dataBucket.grantReadWrite(smExecutionRole);
    // grantPull adds the exact, complete ECR pull action set SageMaker needs:
    // ecr:BatchGetImage, ecr:GetDownloadUrlForLayer, AND
    // ecr:BatchCheckLayerAvailability on the worker repo, plus the account-level
    // ecr:GetAuthorizationToken. (On an imported repo the grant lands in the
    // role's identity policy, which is sufficient for a same-account pull.)
    workerRepo.grantPull(smExecutionRole);
    smExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: 'Logs',
      actions: ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents'],
      resources: [`arn:aws:logs:${this.region}:${this.account}:log-group:/aws/sagemaker/*`],
    }));

    const smModel = new sagemaker.CfnModel(this, 'SmModel', {
      executionRoleArn: smExecutionRole.roleArn,
      primaryContainer: {
        image: workerImageUri,
        mode: 'SingleModel',
      },
    });
    // CRITICAL ordering: SageMaker validates it can pull the container image at
    // Model-creation time by assuming the execution role. The ECR-pull (and S3)
    // grants live in the role's *DefaultPolicy*, a separate AWS::IAM::Policy
    // resource. CfnModel only references the role's ARN, so without this CFN
    // would create SmModel as soon as the role exists -- before the policy
    // attaches -- and the pull fails ("cannot pull ECR image") against a role
    // that has no ECR permissions yet. Depending on the role construct pulls in
    // its DefaultPolicy child, forcing the grants to attach first.
    smModel.node.addDependency(smExecutionRole);

    // Async inference: SageMaker downloads the job-input JSON from
    // InputLocation (written by the backend, see put_job_input in
    // server/storage_s3.py) and POSTs its bytes to the container's
    // /invocations; results land under sm-output/ in the data bucket.
    const smEndpointConfig = new sagemaker.CfnEndpointConfig(this, 'SmEndpointConfig', {
      productionVariants: [{
        modelName: smModel.attrModelName,
        variantName: 'main',
        instanceType: 'ml.g5.xlarge',
        initialInstanceCount: 1,
      }],
      asyncInferenceConfig: {
        outputConfig: {
          s3OutputPath: `s3://${dataBucket.bucketName}/sm-output/`,
        },
      },
    });
    smEndpointConfig.addDependency(smModel);

    const smEndpoint = new sagemaker.CfnEndpoint(this, 'SmEndpoint', {
      endpointConfigName: smEndpointConfig.attrEndpointConfigName,
    });
    smEndpoint.addDependency(smEndpointConfig);

    // --- Scale-to-zero: Application Auto Scaling on the endpoint variant --
    // minCapacity 0 lets the GPU instance shut down entirely when idle
    // (billed only while a job is in flight, plus the few-minute cold
    // start). Two policies are needed together -- neither alone covers the
    // full 0<->1 cycle:
    //
    // 1. A target-tracking policy on the async-specific backlog metric
    //    (ApproximateBacklogSizePerInstance, target ~5) drives ordinary
    //    scaling while >=1 instance is already running.
    // 2. Target tracking cannot ever fire *from* zero instances (there's no
    //    "per instance" to compute against), so the documented AWS recipe
    //    for scale-from-zero is a separate step-scaling policy triggered by
    //    a CloudWatch alarm on HasBacklogWithoutCapacity (a metric that only
    //    emits when a request is queued AND there is no capacity to serve
    //    it) to add the first instance.
    const scalableTarget = new appscaling.CfnScalableTarget(this, 'SmScalableTarget', {
      serviceNamespace: 'sagemaker',
      resourceId: `endpoint/${smEndpoint.attrEndpointName}/variant/main`,
      scalableDimension: 'sagemaker:variant:DesiredInstanceCount',
      minCapacity: 0,
      maxCapacity: 1,
    });
    scalableTarget.addDependency(smEndpoint);

    const targetTrackingPolicy = new appscaling.CfnScalingPolicy(this, 'SmTargetTrackingPolicy', {
      policyName: 'tamlil-sm-backlog-target-tracking',
      policyType: 'TargetTrackingScaling',
      scalingTargetId: scalableTarget.ref,
      targetTrackingScalingPolicyConfiguration: {
        targetValue: 5,
        scaleInCooldown: 300,
        scaleOutCooldown: 60,
        customizedMetricSpecification: {
          metricName: 'ApproximateBacklogSizePerInstance',
          namespace: 'AWS/SageMaker',
          statistic: 'Average',
          dimensions: [
            { name: 'EndpointName', value: smEndpoint.attrEndpointName },
            { name: 'VariantName', value: 'main' },
          ],
        },
      },
    });
    targetTrackingPolicy.addDependency(scalableTarget);

    const scaleFromZeroPolicy = new appscaling.CfnScalingPolicy(this, 'SmScaleFromZeroPolicy', {
      policyName: 'tamlil-sm-scale-from-zero',
      policyType: 'StepScaling',
      scalingTargetId: scalableTarget.ref,
      stepScalingPolicyConfiguration: {
        adjustmentType: 'ChangeInCapacity',
        metricAggregationType: 'Maximum',
        cooldown: 300,
        stepAdjustments: [{ scalingAdjustment: 1, metricIntervalLowerBound: 0 }],
      },
    });
    scaleFromZeroPolicy.addDependency(scalableTarget);

    new cloudwatch.CfnAlarm(this, 'SmBacklogWithoutCapacityAlarm', {
      alarmDescription: 'Scale the SageMaker worker endpoint 0 -> 1 when a job is queued with no capacity to serve it.',
      namespace: 'AWS/SageMaker',
      metricName: 'HasBacklogWithoutCapacity',
      dimensions: [
        { name: 'EndpointName', value: smEndpoint.attrEndpointName },
        { name: 'VariantName', value: 'main' },
      ],
      statistic: 'Average',
      period: 60,
      evaluationPeriods: 1,
      datapointsToAlarm: 1,
      threshold: 1,
      comparisonOperator: 'GreaterThanOrEqualToThreshold',
      treatMissingData: 'missing',
      alarmActions: [scaleFromZeroPolicy.ref],
    });

    // --- Backend: FastAPI packaged as a Lambda container image --------
    // ARM64: the image (incl. the Lambda Web Adapter extension binary) is built
    // on the local arm64 machine, so the function must run arm64 too — an x86_64
    // function can't exec the arm64 adapter ("exec format error").
    const api = new lambda.DockerImageFunction(this, 'Api', {
      code: lambda.DockerImageCode.fromImageAsset(path.join(__dirname, '..', '..', 'server'), {
        platform: ecr_assets.Platform.LINUX_ARM64,
      }),
      architecture: lambda.Architecture.ARM_64,
      memorySize: 1024,
      timeout: cdk.Duration.seconds(60),
      environment: {
        TAMLIL_STORAGE: 's3',
        TAMLIL_DATA_BUCKET: dataBucket.bucketName,
        TAMLIL_ORIGIN_SECRET: originSecret,
        // Lambda Web Adapter readiness probe hits this path; it is exempt from
        // the origin-secret check in the app so the local probe (no header)
        // succeeds.
        AWS_LWA_READINESS_CHECK_PATH: '/api/health',
        // Phase B: the real GPU pipeline exists now, so the transcribe route's
        // TAMLIL_TRANSCRIBE_ENABLED hook is switched on and pointed at the
        // SageMaker async endpoint above (see server/app.py's `transcribe`).
        TAMLIL_TRANSCRIBE_ENABLED: 'true',
        TAMLIL_SM_ENDPOINT: smEndpoint.attrEndpointName,
        // Upload quota policy, explicit at deploy time. TAMLIL_QUOTA_UNLIMITED
        // REPLACES quotas.py's default unlimited list, so it must name EVERY
        // user who should be uncapped (comma-separated usernames, matching
        // lines in the users file). Empty by default: every account gets the
        // capped tier unless you opt one out.
        TAMLIL_QUOTA_UNLIMITED: process.env.TAMLIL_QUOTA_UNLIMITED ?? '',
        TAMLIL_QUOTA_MAX_RECORDINGS: process.env.TAMLIL_QUOTA_MAX_RECORDINGS ?? '2',
        TAMLIL_QUOTA_MAX_HOURS: process.env.TAMLIL_QUOTA_MAX_HOURS ?? '2',
      },
    });
    dataBucket.grantReadWrite(api);
    api.addToRolePolicy(new iam.PolicyStatement({
      sid: 'InvokeTranscribeWorker',
      actions: ['sagemaker:InvokeEndpointAsync'],
      resources: [smEndpoint.attrEndpointArn],
    }));

    // AuthType NONE: the Function URL is publicly reachable, but the app rejects
    // any request lacking the correct `x-origin-verify` secret header, which only
    // CloudFront injects (see the /api behavior below). This avoids CloudFront
    // OAC SigV4 signing to the Function URL, which proved unreliable.
    const fnUrl = api.addFunctionUrl({ authType: lambda.FunctionUrlAuthType.NONE });

    // --- CloudFront distribution ---------------------------------------
    const customDomain = !preview;

    const distribution = new cf.Distribution(this, 'Distribution', {
      defaultRootObject: 'index.html',
      ...(customDomain
        ? {
            domainNames: [props.domainName],
            certificate: props.certificate,
            minimumProtocolVersion: cf.SecurityPolicyProtocol.TLS_V1_2_2021,
          }
        : {}),
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(siteBucket),
        viewerProtocolPolicy: cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        functionAssociations: [basicAuthAssociation],
      },
      additionalBehaviors: {
        '/api/*': {
          // Plain HTTP origin to the Function URL (no OAC). CloudFront injects
          // the secret `x-origin-verify` header so only it can use the URL.
          origin: new origins.FunctionUrlOrigin(fnUrl, {
            customHeaders: { 'x-origin-verify': originSecret },
          }),
          viewerProtocolPolicy: cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          allowedMethods: cf.AllowedMethods.ALLOW_ALL,
          cachePolicy: cf.CachePolicy.CACHING_DISABLED,
          // Forward viewer headers (except Host) so the app sees content-type
          // etc. The edge Basic Auth function strips Authorization before the
          // origin request.
          originRequestPolicy: cf.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          functionAssociations: [basicAuthAssociation],
        },
        '/audio/*': {
          origin: origins.S3BucketOrigin.withOriginAccessControl(dataBucket),
          viewerProtocolPolicy: cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          functionAssociations: [basicAuthAssociation],
        },
      },
      // No distribution-level errorResponses: this app is state-routed
      // (no client-side URL routes/deep links — users only ever load "/",
      // served via defaultRootObject below), so no SPA fallback is needed.
      // A distribution-level errorResponses would apply to every behavior,
      // masking real 403/404s from the /api/* Lambda and /audio/* DataBucket
      // as 200 index.html — the frontend couldn't tell failure from success.
    });

    // --- Route 53 alias records -----------------------------------------
    if (customDomain) {
      const zone = route53.HostedZone.fromHostedZoneAttributes(this, 'Zone', {
        hostedZoneId: props.hostedZoneId,
        zoneName: props.zoneName,
      });
      const recordName = props.domainName.endsWith(`.${props.zoneName}`)
        ? props.domainName.slice(0, -(props.zoneName.length + 1))
        : props.domainName;
      const target = route53.RecordTarget.fromAlias(new targets.CloudFrontTarget(distribution));

      new route53.ARecord(this, 'Alias', { zone, recordName, target });
      new route53.AaaaRecord(this, 'AliasAAAA', { zone, recordName, target });
    }

    // --- Outputs ---------------------------------------------------------
    new cdk.CfnOutput(this, 'DistributionDomainName', { value: distribution.distributionDomainName });
    new cdk.CfnOutput(this, 'SiteBucketName', { value: siteBucket.bucketName });
    new cdk.CfnOutput(this, 'DataBucketName', { value: dataBucket.bucketName });
    new cdk.CfnOutput(this, 'ApiFunctionUrl', { value: fnUrl.url });
    new cdk.CfnOutput(this, 'ApiSmEndpoint', { value: smEndpoint.attrEndpointName });
  }
}
