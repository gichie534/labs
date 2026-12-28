# Topic 8: Interactive Amazon Lex V2 bot with Amazon Polly neural voice (`Joanna`) answering
# customer questions about service status and FAQs using Bedrock.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/lex/v2-bot?ref=aws-lex-v2-bot-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/lex/v2-bot"
}

dependency "lex_lambda" {
  config_path = "../lex-lambda"

  mock_outputs = {
    function_name = "mock-lex-fulfillment"
  }
}

inputs = {
  name                    = "${include.root.locals.lab_prefix}-assistant"
  description             = "Sentilytics conversational assistant powered by Lex V2, Polly, and Bedrock."
  locale_id               = "en_US"
  voice_id                = "Joanna"
  voice_engine            = "neural"
  fulfillment_lambda_name = dependency.lex_lambda.outputs.function_name

  intents = {
    CheckServiceStatus = {
      description = "Report current service status and recent customer sentiment trends."
      sample_utterances = [
        "What is the service status",
        "How is shipping performing this week",
        "Are there any active customer complaints",
        "Give me the weekly feedback summary",
      ]
    }

    AskFAQ = {
      description = "Answer customer policy and product questions grounded in the Sentilytics FAQ knowledge base."
      sample_utterances = [
        "What is your refund policy",
        "How long does shipping take",
        "How do I reset my dashboard settings",
        "What is the support SLA",
      ]
    }
  }

  tags = {
    Environment = "lab"
    Component   = "genai-lex"
  }
}
